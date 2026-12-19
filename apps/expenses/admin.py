import csv
from pathlib import Path

from django.contrib import admin, messages
from django.contrib.admin import helpers
from django.core.exceptions import PermissionDenied
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import redirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils import timezone
from django.utils.html import format_html

from apps.adminui.bases import ModelAdmin
from apps.adminui.display import bool_status_column, date_column, money_column
from apps.billing.models import Period
from apps.payments.forms import MonthForm, single_building

from .forms import (
    CancelExpensesForm,
    DateRangeForm,
    ExpenseAdminForm,
    ExpenseChangeForm,
    FundOpeningBalanceForm,
    ReportSettingsForm,
)
from .models import Expense, ExpenseCategory, FundOpeningBalance, ReportSettings
from .reports import cash_book, monthly_report
from .services import ExpenseError, cancel_expense, record_expense, save_opening_balance

DOCUMENT_TYPES = {
    ".pdf": "application/pdf",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
}


def _money_csv(value) -> str:
    return str(value).replace(".", ",")


class SpentMonthFilter(admin.SimpleListFilter):
    title = "месец"
    parameter_name = "spent_month"

    def lookups(self, request, model_admin):
        return [(f"{d:%Y-%m}", f"{d:%m.%Y}") for d in Expense.objects.dates("spent_on", "month")]

    def queryset(self, request, queryset):
        if not self.value():
            return queryset
        try:
            year, month = Period.parse(self.value())
        except ValueError:
            return queryset.none()
        return queryset.filter(spent_on__year=year, spent_on__month=month)


spent_on_column = date_column("spent_on", "Дата на разхода")
amount_column = money_column("amount", "Сума")
cancelled_column = bool_status_column(
    "is_cancelled",
    "Статус",
    true=("анулиран", "danger"),
    false=("активен", "success"),
)


@admin.register(Expense)
class ExpenseAdmin(ModelAdmin):
    list_display = (
        spent_on_column,
        "building",
        "fund",
        "category",
        amount_column,
        "method",
        "supplier",
        "document_number",
        "document_link",
        cancelled_column,
    )
    list_filter = ("building", "fund", "category", SpentMonthFilter, "is_cancelled")
    search_fields = ("supplier", "description", "document_number")
    list_select_related = ("building", "fund", "category")
    actions = ("cancel_expenses",)

    LOCKED_FIELDS = ("building", "fund", "category", "spent_on", "amount", "method")
    DETAIL_FIELDS = (
        "created_by",
        "created_at",
        "is_cancelled",
        "cancelled_at",
        "cancelled_by",
        "cancel_reason",
        "document_link",
    )

    def get_form(self, request, obj=None, change=False, **kwargs):
        kwargs["form"] = ExpenseAdminForm if obj is None else ExpenseChangeForm
        return super().get_form(request, obj, change=change, **kwargs)

    def get_fields(self, request, obj=None):
        if obj is None:
            return tuple(ExpenseAdminForm.Meta.fields)
        editable = tuple(ExpenseChangeForm.Meta.fields)
        if not self.has_change_permission(request, obj):
            # A read-only FileField renders its /media/ URL; document_link covers it.
            editable = tuple(f for f in editable if f != "document_file")
        return self.LOCKED_FIELDS + editable + self.DETAIL_FIELDS

    def get_readonly_fields(self, request, obj=None):
        return () if obj is None else self.LOCKED_FIELDS + self.DETAIL_FIELDS

    def has_delete_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        if obj is not None and obj.is_cancelled:
            return False
        return super().has_change_permission(request, obj)

    def has_cancel_permission(self, request):
        return request.user.has_perm("expenses.cancel_expense")

    def get_actions(self, request):
        actions = super().get_actions(request)
        actions.pop("delete_selected", None)
        return actions

    @admin.display(description="Документ")
    def document_link(self, obj):
        if obj is None or not obj.document_file:
            return "—"
        url = reverse("admin:expenses_expense_document", args=[obj.pk])
        return format_html('<a href="{}" target="_blank">Документ</a>', url)

    def get_changeform_initial_data(self, request):
        initial = super().get_changeform_initial_data(request)
        initial.setdefault("spent_on", timezone.localdate())
        building = single_building()
        if building is not None:
            initial.setdefault("building", building.pk)
        return initial

    def save_model(self, request, obj, form, change):
        if not change:
            result = record_expense(obj, user=request.user)
            for warning in result.warnings:
                messages.warning(request, warning)
        else:
            obj.save(update_fields=["supplier", "description", "document_number", "document_file"])

    def add_view(self, request, form_url="", extra_context=None):
        try:
            return super().add_view(request, form_url, extra_context)
        except ExpenseError as exc:
            messages.error(request, str(exc))
            return redirect(request.get_full_path())

    @admin.action(description="Анулирай избраните разходи", permissions=["cancel"])
    def cancel_expenses(self, request, queryset):
        form = CancelExpensesForm(request.POST if "apply" in request.POST else None)
        if "apply" in request.POST and form.is_valid():
            done = 0
            for expense in queryset.filter(is_cancelled=False):
                try:
                    cancel_expense(expense, user=request.user, reason=form.cleaned_data["reason"])
                except ExpenseError as exc:
                    messages.error(request, f"{expense}: {exc}")
                else:
                    done += 1
            messages.success(request, f"Анулирани: {done}.")
            return None
        context = {
            **self.admin_site.each_context(request),
            "opts": self.model._meta,
            "title": "Анулиране на разходи",
            "expenses": queryset,
            "form": form,
            "action_checkbox_name": helpers.ACTION_CHECKBOX_NAME,
        }
        return TemplateResponse(request, "admin/expenses/expense/cancel.html", context)

    def get_urls(self):
        wrap = self.admin_site.admin_view
        custom = [
            path(
                "reports/monthly/",
                wrap(self.monthly_view),
                name="expenses_expense_monthly_report",
            ),
            path(
                "reports/monthly/print/",
                wrap(self.monthly_print_view),
                name="expenses_expense_monthly_print",
            ),
            path(
                "reports/monthly/csv/",
                wrap(self.monthly_csv_view),
                name="expenses_expense_monthly_csv",
            ),
            path(
                "reports/monthly/entrance/",
                wrap(self.entrance_view),
                name="expenses_expense_entrance_report",
            ),
            path(
                "reports/cash-book/",
                wrap(self.cash_book_view),
                name="expenses_expense_cash_book",
            ),
            path(
                "reports/cash-book/print/",
                wrap(self.cash_book_print_view),
                name="expenses_expense_cash_book_print",
            ),
            path(
                "reports/cash-book/csv/",
                wrap(self.cash_book_csv_view),
                name="expenses_expense_cash_book_csv",
            ),
            path(
                "<path:object_id>/document/",
                wrap(self.document_view),
                name="expenses_expense_document",
            ),
        ]
        return custom + super().get_urls()

    def _require_reports(self, request):
        user = request.user
        if not (user.has_perm("expenses.view_expense") and user.has_perm("payments.view_payment")):
            raise PermissionDenied

    def _context(self, request, title, **extra):
        return {
            **self.admin_site.each_context(request),
            "opts": self.model._meta,
            "title": title,
            **extra,
        }

    def _month_report(self, request):
        """Return (form, report or None) for the month pages."""
        self._require_reports(request)
        form = MonthForm.from_request(request.GET)
        if not (form.is_bound and form.is_valid()):
            return form, None
        year, month = Period.parse(form.cleaned_data["month"])
        report = monthly_report(form.cleaned_data["building"], year, month, timezone.localdate())
        return form, report

    def monthly_view(self, request):
        form, report = self._month_report(request)
        context = self._context(request, "Месечен отчет", form=form, report=report)
        if report is not None:
            context["month"] = form.cleaned_data["month"]
        return TemplateResponse(request, "admin/expenses/monthly_report.html", context)

    def monthly_print_view(self, request):
        form, report = self._month_report(request)
        if report is None:
            return redirect("admin:expenses_expense_monthly_report")
        context = {"report": report, "generated_on": timezone.localdate()}
        return TemplateResponse(request, "expenses/print/monthly_report.html", context)

    def entrance_view(self, request):
        form, report = self._month_report(request)
        if report is None:
            return redirect("admin:expenses_expense_monthly_report")
        settings = ReportSettings.objects.filter(building=report.building).first()
        context = {
            "report": report,
            "show_debtor_units": bool(settings and settings.show_debtor_units),
            "generated_on": timezone.localdate(),
        }
        return TemplateResponse(request, "expenses/print/entrance_report.html", context)

    def monthly_csv_view(self, request):
        form, report = self._month_report(request)
        if report is None:
            return redirect("admin:expenses_expense_monthly_report")
        response = HttpResponse(content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = (
            f'attachment; filename="mesechen-otchet-{report.year}-{report.month:02d}.csv"'
        )
        response.write("\ufeff")
        writer = csv.writer(response, delimiter=";")
        writer.writerow(
            [
                "Фонд",
                "Салдо в началото",
                "Въведено начално салдо",
                "Събрано",
                "Разходи",
                "Салдо в края",
            ]
        )
        for row in report.rows:
            writer.writerow(
                [
                    row.fund.name,
                    _money_csv(row.opening),
                    _money_csv(row.initial),
                    _money_csv(row.collected),
                    _money_csv(row.expenses),
                    _money_csv(row.closing),
                ]
            )
            for item in row.categories:
                label = f"Разход: {item.category}"
                writer.writerow(["", "", "", "", label, _money_csv(item.amount)])
        writer.writerow(
            [
                "Неразпределени аванси",
                _money_csv(report.advances_opening),
                "",
                "",
                "",
                _money_csv(report.advances_closing),
            ]
        )
        totals = report.totals
        writer.writerow(
            [
                "Общо",
                _money_csv(report.grand_opening),
                _money_csv(totals.initial),
                _money_csv(totals.collected),
                _money_csv(totals.expenses),
                _money_csv(report.grand_closing),
            ]
        )
        return response

    def _cash_book(self, request):
        self._require_reports(request)
        form = DateRangeForm.from_request(request.GET)
        if not (form.is_bound and form.is_valid()):
            return form, None
        data = form.cleaned_data
        return form, cash_book(data["building"], data["date_from"], data["date_to"])

    def cash_book_view(self, request):
        form, book = self._cash_book(request)
        context = self._context(request, "Книга на приходите и разходите", form=form, book=book)
        return TemplateResponse(request, "admin/expenses/cash_book.html", context)

    def cash_book_print_view(self, request):
        form, book = self._cash_book(request)
        if book is None:
            return redirect("admin:expenses_expense_cash_book")
        context = {"book": book, "generated_on": timezone.localdate()}
        return TemplateResponse(request, "expenses/print/cash_book.html", context)

    def cash_book_csv_view(self, request):
        form, book = self._cash_book(request)
        if book is None:
            return redirect("admin:expenses_expense_cash_book")
        response = HttpResponse(content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = (
            f'attachment; filename="kniga-prihodi-razhodi-{book.date_from:%Y-%m-%d}'
            f'-{book.date_to:%Y-%m-%d}.csv"'
        )
        response.write("\ufeff")
        writer = csv.writer(response, delimiter=";")
        writer.writerow(
            [
                "Дата",
                "Вид",
                "Документ",
                "Обект/Доставчик",
                "Фонд",
                "Описание",
                "Приход",
                "Разход",
                "Салдо",
            ]
        )
        writer.writerow(["Начално салдо", "", "", "", "", "", "", "", _money_csv(book.opening)])
        for line in book.lines:
            writer.writerow(
                [
                    f"{line.date:%d.%m.%Y}",
                    line.kind,
                    line.document,
                    line.counterpart,
                    line.funds_text,
                    line.description,
                    _money_csv(line.income),
                    _money_csv(line.expense),
                    _money_csv(line.running),
                ]
            )
        writer.writerow(
            [
                "Общо",
                "",
                "",
                "",
                "",
                "",
                _money_csv(book.income_total),
                _money_csv(book.expense_total),
                _money_csv(book.closing),
            ]
        )
        return response

    def document_view(self, request, object_id):
        if not self.has_view_permission(request):
            raise PermissionDenied
        expense = self.get_object(request, object_id)
        if expense is None or not expense.document_file:
            raise Http404("Няма такъв документ.")
        try:
            handle = expense.document_file.open("rb")
        except (FileNotFoundError, ValueError, OSError):
            raise Http404("Няма такъв документ.") from None
        name = Path(expense.document_file.name).name
        content_type = DOCUMENT_TYPES.get(Path(name).suffix.lower())
        if content_type is None:
            response = FileResponse(
                handle, as_attachment=True, filename=name, content_type="application/octet-stream"
            )
        else:
            response = FileResponse(handle, filename=name, content_type=content_type)
        response["X-Content-Type-Options"] = "nosniff"
        return response


@admin.register(ExpenseCategory)
class ExpenseCategoryAdmin(ModelAdmin):
    list_display = ("name", "is_active")
    list_filter = ("is_active",)
    search_fields = ("name",)


as_of_column = date_column("as_of", "Към дата")
opening_amount_column = money_column("amount", "Сума")


@admin.register(FundOpeningBalance)
class FundOpeningBalanceAdmin(ModelAdmin):
    form = FundOpeningBalanceForm
    list_display = ("fund", "building", as_of_column, opening_amount_column)
    list_filter = ("fund__building",)
    search_fields = ("fund__name",)
    ordering = ("fund__building__name", "fund__name", "-as_of")
    list_select_related = ("fund__building",)

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.display(description="Сграда", ordering="fund__building")
    def building(self, obj):
        return obj.fund.building

    def save_model(self, request, obj, form, change):
        stored = None
        if change:
            stored = (
                FundOpeningBalance.objects.filter(pk=obj.pk).values_list("as_of", flat=True).first()
            )
        save_opening_balance(obj, previous_as_of=stored)

    def _guard(self, request, view, *args, **kwargs):
        try:
            return view(request, *args, **kwargs)
        except ExpenseError as exc:
            messages.error(request, str(exc))
            return redirect(request.get_full_path())

    def add_view(self, request, form_url="", extra_context=None):
        return self._guard(request, super().add_view, form_url, extra_context)

    def change_view(self, request, object_id, form_url="", extra_context=None):
        return self._guard(request, super().change_view, object_id, form_url, extra_context)


@admin.register(ReportSettings)
class ReportSettingsAdmin(ModelAdmin):
    form = ReportSettingsForm
    list_display = ("building", "show_debtor_units")
    ordering = ("building__name",)
