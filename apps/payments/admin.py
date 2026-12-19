import csv
from datetime import date

from django.contrib import admin, messages
from django.contrib.admin import helpers
from django.core.exceptions import PermissionDenied
from django.db.models import Sum
from django.http import Http404, HttpResponse, HttpResponseRedirect, JsonResponse
from django.shortcuts import redirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils import timezone
from django.utils.html import format_html, format_html_join
from unfold.decorators import display

from apps.adminui.bases import ModelAdmin, TabularInline
from apps.adminui.display import bool_status_column, date_column, fmt_money, money_column
from apps.billing.models import Period
from apps.registry.models import Unit

from . import balances
from .forms import (
    BuildingDateForm,
    CancelPaymentsForm,
    MonthForm,
    PaymentAdminForm,
    ReceiptSettingsForm,
    UnitDateForm,
    single_building,
)
from .models import Payment, PaymentAllocation, PaymentMethod, ReceiptSettings
from .services import PaymentError, cancel_payment, record_payment

ZERO = balances.ZERO


def _money_csv(value) -> str:
    return str(value).replace(".", ",")


class PaidMonthFilter(admin.SimpleListFilter):
    title = "месец"
    parameter_name = "paid_month"

    def lookups(self, request, model_admin):
        return [(f"{d:%Y-%m}", f"{d:%m.%Y}") for d in Payment.objects.dates("paid_on", "month")]

    def queryset(self, request, queryset):
        if not self.value():
            return queryset
        try:
            year, month = Period.parse(self.value())
        except ValueError:
            return queryset.none()
        return queryset.filter(paid_on__year=year, paid_on__month=month)


class PaymentAllocationInline(TabularInline):
    model = PaymentAllocation
    fields = ("charge_period", "charge_type", "fund", "amount_display")
    readonly_fields = fields
    extra = 0
    max_num = 0
    can_delete = False

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .select_related("charge__period", "charge__charge_type__fund")
        )

    def has_view_permission(self, request, obj=None):
        return request.user.has_perm("payments.view_payment")

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.display(description="Период")
    def charge_period(self, obj):
        return obj.charge.period

    @admin.display(description="Вид задължение")
    def charge_type(self, obj):
        return obj.charge.charge_type

    @admin.display(description="Фонд")
    def fund(self, obj):
        return obj.charge.charge_type.fund

    @admin.display(description="Сума")
    def amount_display(self, obj):
        return fmt_money(obj.amount)


paid_on_column = date_column("paid_on", "Дата на плащане")
amount_column = money_column("amount", "Сума")
cancelled_column = bool_status_column(
    "is_cancelled",
    "Статус",
    true=("анулирано", "danger"),
    false=("активно", "success"),
)


@admin.register(Payment)
class PaymentAdmin(ModelAdmin):
    form = PaymentAdminForm
    change_list_template = "admin/payments/payment/change_list.html"
    list_display = (
        paid_on_column,
        "unit",
        amount_column,
        "method",
        "receipt_number",
        "payer_text",
        "allocated_display",
        "advance_display",
        cancelled_column,
    )
    list_filter = ("building", "method", PaidMonthFilter, "is_cancelled")
    search_fields = ("receipt_number", "unit__number", "payer_name", "reference")
    list_select_related = ("unit__entrance", "building")
    actions = ("cancel_payments",)

    DETAIL_FIELDS = (
        "receipt_number",
        "receipt_link",
        "created_by",
        "created_at",
        "is_cancelled",
        "cancelled_at",
        "cancelled_by",
        "cancel_reason",
        "covered_summary",
    )

    class Media:
        js = ("payments/payment_form.js",)

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(_allocated=Sum("allocations__amount"))

    def get_inlines(self, request, obj):
        return [PaymentAllocationInline] if obj is not None else []

    def get_fields(self, request, obj=None):
        fields = tuple(self.form.Meta.fields)
        return fields if obj is None else fields + self.DETAIL_FIELDS

    def get_readonly_fields(self, request, obj=None):
        return () if obj is None else self.DETAIL_FIELDS

    def has_delete_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_cancel_permission(self, request):
        return request.user.has_perm("payments.cancel_payment")

    @admin.display(description="Платил")
    def payer_text(self, obj):
        return obj.payer_display or "—"

    @display(description="Разпределено", formatting="price")
    def allocated_display(self, obj):
        return "—" if obj.is_cancelled else fmt_money(obj._allocated or ZERO)

    @display(description="Аванс", formatting="price")
    def advance_display(self, obj):
        return "—" if obj.is_cancelled else fmt_money(obj.amount - (obj._allocated or ZERO))

    @admin.display(description="Разписка")
    def receipt_link(self, obj):
        if obj is None or obj.method != PaymentMethod.CASH:
            return "—"
        url = reverse("admin:payments_payment_receipt", args=[obj.pk])
        return format_html('<a href="{}" target="_blank">Печат на разписка</a>', url)

    @admin.display(description="Покрива")
    def covered_summary(self, obj):
        if obj is None or obj.pk is None or obj.is_cancelled:
            return "—"
        allocations = list(obj.allocations.select_related("charge__period", "charge__charge_type"))
        advance = obj.amount - sum((a.amount for a in allocations), ZERO)
        items = format_html_join(
            "",
            "<li>{} – {} – {} €</li>",
            ((a.charge.period, a.charge.charge_type.name, a.amount) for a in allocations),
        )
        return format_html("<ul>{}</ul>Аванс: {} €", items, advance)

    def get_changeform_initial_data(self, request):
        initial = super().get_changeform_initial_data(request)
        initial.setdefault("paid_on", timezone.localdate())
        initial.setdefault("method", PaymentMethod.CASH)
        unit_id = request.GET.get("unit", "")
        unit = None
        if unit_id.isascii() and unit_id.isdigit():
            unit = Unit.objects.select_related("entrance").filter(pk=int(unit_id)).first()
        if unit is not None:
            initial["unit"] = unit.pk
            initial["building"] = unit.entrance.building_id
        else:
            initial.pop("unit", None)
            building = single_building()
            if building is not None:
                initial.setdefault("building", building.pk)
        return initial

    def save_model(self, request, obj, form, change):
        if not change:
            record_payment(obj, user=request.user)

    def add_view(self, request, form_url="", extra_context=None):
        try:
            return super().add_view(request, form_url, extra_context)
        except PaymentError as exc:
            messages.error(request, str(exc))
            return redirect(request.get_full_path())

    def response_add(self, request, obj, post_url_continue=None):
        if not self.has_view_permission(request, obj):
            return super().response_add(request, obj, post_url_continue)
        allocations = list(obj.allocations.select_related("charge__period", "charge__charge_type"))
        advance = obj.amount - sum((a.amount for a in allocations), ZERO)
        covered = format_html_join(
            ", ",
            "{} – {} ({} €)",
            ((a.charge.period, a.charge.charge_type.name, a.amount) for a in allocations),
        )
        message = format_html(
            "Плащането е записано: {} €. Покрити задължения: {}. Аванс: {} €.",
            obj.amount,
            covered or "няма",
            advance,
        )
        if obj.method == PaymentMethod.CASH:
            link = reverse("admin:payments_payment_receipt", args=[obj.pk])
            message = format_html(
                '{} <a href="{}" target="_blank">Печат на разписка {}</a>',
                message,
                link,
                obj.receipt_number,
            )
        messages.success(request, message)
        return HttpResponseRedirect(reverse("admin:payments_payment_change", args=[obj.pk]))

    @admin.action(description="Анулирай избраните плащания", permissions=["cancel"])
    def cancel_payments(self, request, queryset):
        form = CancelPaymentsForm(request.POST if "apply" in request.POST else None)
        if "apply" in request.POST and form.is_valid():
            done = 0
            for payment in queryset.filter(is_cancelled=False):
                try:
                    cancel_payment(payment, user=request.user, reason=form.cleaned_data["reason"])
                except PaymentError as exc:
                    messages.error(request, f"{payment}: {exc}")
                else:
                    done += 1
            messages.success(request, f"Анулирани: {done}.")
            return None
        context = {
            **self.admin_site.each_context(request),
            "opts": self.model._meta,
            "title": "Анулиране на плащания",
            "payments": queryset,
            "form": form,
            "action_checkbox_name": helpers.ACTION_CHECKBOX_NAME,
        }
        return TemplateResponse(request, "admin/payments/payment/cancel.html", context)

    def get_urls(self):
        wrap = self.admin_site.admin_view
        custom = [
            path("dashboard/", wrap(self.dashboard_view), name="payments_payment_dashboard"),
            path("debtors/", wrap(self.debtors_view), name="payments_payment_debtors"),
            path(
                "debtors/print/",
                wrap(self.debtors_print_view),
                name="payments_payment_debtors_print",
            ),
            path("debtors/csv/", wrap(self.debtors_csv_view), name="payments_payment_debtors_csv"),
            path("balance/", wrap(self.balance_view), name="payments_payment_balance"),
            path(
                "balance/<int:unit_id>/print/",
                wrap(self.statement_view),
                name="payments_payment_statement",
            ),
            path("unit-due/", wrap(self.unit_due_view), name="payments_payment_unit_due"),
            path(
                "<path:object_id>/receipt/",
                wrap(self.receipt_view),
                name="payments_payment_receipt",
            ),
        ]
        return custom + super().get_urls()

    def _require_view(self, request):
        if not self.has_view_permission(request):
            raise PermissionDenied

    def _context(self, request, title, **extra):
        return {
            **self.admin_site.each_context(request),
            "opts": self.model._meta,
            "title": title,
            **extra,
        }

    def dashboard_view(self, request):
        self._require_view(request)
        form = MonthForm.from_request(request.GET)
        context = self._context(request, "Табло", form=form)
        if form.is_bound and form.is_valid():
            building = form.cleaned_data["building"]
            year, month = Period.parse(form.cleaned_data["month"])
            report = balances.dashboard(building, year, month, timezone.localdate())
            context.update(
                report=report,
                month=form.cleaned_data["month"],
                period=Period.objects.filter(year=year, month=month).first(),
            )
        return TemplateResponse(request, "admin/payments/dashboard.html", context)

    def _debtors_form(self, request):
        form = BuildingDateForm.from_request(request.GET)
        return form, (form.is_bound and form.is_valid())

    def debtors_view(self, request):
        self._require_view(request)
        form, valid = self._debtors_form(request)
        context = self._context(request, "Длъжници", form=form)
        if valid:
            building, as_of = form.cleaned_data["building"], form.cleaned_data["as_of"]
            rows, total = balances.debtors(building, as_of)
            context.update(rows=rows, total=total, building=building, as_of=as_of)
        return TemplateResponse(request, "admin/payments/debtors.html", context)

    def debtors_print_view(self, request):
        self._require_view(request)
        form, valid = self._debtors_form(request)
        if not valid:
            return redirect("admin:payments_payment_debtors")
        building, as_of = form.cleaned_data["building"], form.cleaned_data["as_of"]
        rows, total = balances.debtors(building, as_of)
        context = {
            "building": building,
            "as_of": as_of,
            "rows": rows,
            "total": total,
            "generated_on": timezone.localdate(),
        }
        return TemplateResponse(request, "payments/print/debtors.html", context)

    def debtors_csv_view(self, request):
        self._require_view(request)
        form, valid = self._debtors_form(request)
        if not valid:
            return redirect("admin:payments_payment_debtors")
        building, as_of = form.cleaned_data["building"], form.cleaned_data["as_of"]
        rows, total = balances.debtors(building, as_of)
        response = HttpResponse(content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = f'attachment; filename="dlazhnitsi-{as_of:%Y-%m-%d}.csv"'
        response.write("\ufeff")
        writer = csv.writer(response, delimiter=";")
        writer.writerow(
            ["Обект", "Собственици", "Просрочена сума", "Най-стар падеж", "Дни закъснение"]
        )
        for row in rows:
            balance = row.balance
            writer.writerow(
                [
                    str(balance.unit),
                    ", ".join(row.owners),
                    _money_csv(balance.overdue),
                    f"{balance.oldest_unpaid_due:%d.%m.%Y}" if balance.oldest_unpaid_due else "",
                    balance.days_late if balance.days_late is not None else "",
                ]
            )
        writer.writerow(["Общо", "", _money_csv(total), "", ""])
        return response

    def balance_view(self, request):
        self._require_view(request)
        form = UnitDateForm.from_request(request.GET)
        context = self._context(request, "Баланс на обект", form=form)
        if form.is_bound and form.is_valid():
            unit, as_of = form.cleaned_data["unit"], form.cleaned_data["as_of"]
            context.update(
                statement=balances.unit_statement(unit, as_of, timezone.localdate()),
                print_url=(
                    reverse("admin:payments_payment_statement", args=[unit.pk])
                    + f"?as_of={as_of:%Y-%m-%d}"
                ),
            )
        return TemplateResponse(request, "admin/payments/balance.html", context)

    def statement_view(self, request, unit_id):
        self._require_view(request)
        unit = Unit.objects.select_related("entrance__building").filter(pk=unit_id).first()
        if unit is None:
            raise Http404("Няма такъв обект.")
        today = timezone.localdate()
        try:
            as_of = date.fromisoformat(request.GET.get("as_of", ""))
        except ValueError:
            as_of = today
        statement = balances.unit_statement(unit, as_of, today)
        context = {"statement": statement, "generated_on": statement.generated_on}
        return TemplateResponse(request, "payments/print/statement.html", context)

    def receipt_view(self, request, object_id):
        self._require_view(request)
        payment = self.get_object(request, object_id)
        if payment is None or payment.method != PaymentMethod.CASH:
            raise Http404("Няма такава разписка.")
        allocations = list(
            payment.allocations.select_related("charge__period", "charge__charge_type")
        )
        context = {
            "payment": payment,
            "allocations": allocations,
            "advance": payment.amount - sum((a.amount for a in allocations), ZERO),
            "generated_on": timezone.localdate(),
        }
        return TemplateResponse(request, "payments/print/receipt.html", context)

    def unit_due_view(self, request):
        if not self.has_add_permission(request):
            raise PermissionDenied
        raw = request.GET.get("unit", "")
        unit = None
        if raw.isascii() and raw.isdigit():
            unit = Unit.objects.select_related("entrance").filter(pk=int(raw)).first()
        if unit is None:
            return JsonResponse({"error": "Невалиден обект."}, status=400)
        balance = balances.unit_balance(unit, timezone.localdate())
        return JsonResponse(
            {
                "due": str(balance.due),
                "advance": str(balance.advance),
                "overdue": str(balance.overdue),
            }
        )


@admin.register(ReceiptSettings)
class ReceiptSettingsAdmin(ModelAdmin):
    form = ReceiptSettingsForm
    list_display = ("building", "prefix", "start_year", "start_number")
    ordering = ("building__name",)
