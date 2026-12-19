from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count
from django.http import Http404
from django.shortcuts import redirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils import timezone

from apps.adminui.bases import ModelAdmin
from apps.adminui.display import bool_status_column, date_column, money_column
from apps.registry.models import Building

from .calculator import CalculationError, allocate, is_due
from .forms import ChargeTypeAdminForm, GenerateChargesForm
from .models import Charge, ChargeType, Frequency, Fund, Period
from .services import (
    BillingError,
    PreviewStaleError,
    fund_min_warnings,
    generate_charges,
)

MAX_WARNING_ROWS = 20


def _warn_fund(request, fund):
    below = fund_min_warnings(fund)
    if below:
        messages.warning(
            request,
            f"Фонд „{fund}“: {len(below)} обекта са под минималната месечна вноска.",
        )


min_monthly_column = money_column("min_monthly_per_unit", "Минимум на обект на месец")


@admin.register(Fund)
class FundAdmin(ModelAdmin):
    list_display = ("name", "building", "is_active", min_monthly_column, "min_check")
    list_filter = ("building", "is_active")
    search_fields = ("name",)
    list_select_related = ("building",)
    readonly_fields = ("min_check_detail",)

    @admin.display(description="Минимум")
    def min_check(self, obj):
        if obj.min_monthly_per_unit is None:
            return "—"
        below = fund_min_warnings(obj)
        return f"⚠ {len(below)} обекта под минимума" if below else "✓"

    @admin.display(description="Обекти под минимума")
    def min_check_detail(self, obj):
        if obj is None or obj.pk is None or obj.min_monthly_per_unit is None:
            return "—"
        below = fund_min_warnings(obj)
        if not below:
            return "✓"
        rows = [f"{unit}: {total} < {obj.min_monthly_per_unit}" for unit, total in below]
        text = "; ".join(rows[:MAX_WARNING_ROWS])
        if len(rows) > MAX_WARNING_ROWS:
            text += f"; … (общо {len(rows)})"
        return text

    def response_add(self, request, obj, post_url_continue=None):
        _warn_fund(request, obj)
        return super().response_add(request, obj, post_url_continue)

    def response_change(self, request, obj):
        _warn_fund(request, obj)
        return super().response_change(request, obj)


charge_type_amount_column = money_column("amount", "Сума")
charge_type_valid_from_column = date_column("valid_from", "Валидно от")
charge_type_valid_to_column = date_column("valid_to", "Валидно до")


@admin.register(ChargeType)
class ChargeTypeAdmin(ModelAdmin):
    form = ChargeTypeAdminForm
    autocomplete_fields = ("units", "excluded_units", "entrance", "fund")
    list_display = (
        "name",
        "building",
        "fund",
        "frequency",
        "amount_mode",
        "method",
        charge_type_amount_column,
        "scope",
        charge_type_valid_from_column,
        charge_type_valid_to_column,
        "is_active",
    )
    list_filter = ("building", "fund", "frequency", "is_active")
    search_fields = ("name",)
    list_select_related = ("building", "fund")
    change_form_template = "admin/billing/chargetype/change_form.html"
    fieldsets = (
        ("Основни", {"fields": ("building", "name", "fund", "is_active")}),
        ("Сума", {"fields": ("frequency", "amount_mode", "method", "amount")}),
        (
            "Обхват",
            {
                "fields": (
                    "scope",
                    "entrance",
                    "kinds",
                    "min_floor",
                    "units",
                    "excluded_units",
                    "exclusion_reason",
                )
            },
        ),
        ("Валидност и падеж", {"fields": ("valid_from", "valid_to", "due_day", "due_date")}),
        ("Основание", {"fields": ("decision_date", "decision_file", "note")}),
    )

    def get_urls(self):
        custom = [
            path(
                "<path:object_id>/allocation/",
                self.admin_site.admin_view(self.allocation_view),
                name="billing_chargetype_allocation",
            ),
        ]
        return custom + super().get_urls()

    def response_add(self, request, obj, post_url_continue=None):
        _warn_fund(request, obj.fund)
        return super().response_add(request, obj, post_url_continue)

    def response_change(self, request, obj):
        _warn_fund(request, obj.fund)
        if obj.charges.exists():
            messages.info(request, "Минали начисления не се преизчисляват.")
        return super().response_change(request, obj)

    def allocation_view(self, request, object_id):
        if not self.has_view_permission(request):
            raise PermissionDenied
        charge_type = self.get_object(request, object_id)
        if charge_type is None:
            raise Http404("Няма такъв вид задължение.")
        if charge_type.frequency == Frequency.ONCE:
            default_month = f"{charge_type.valid_from:%Y-%m}"
        else:
            default_month = f"{timezone.localdate():%Y-%m}"
        month = request.GET.get("month") or default_month
        context = {
            **self.admin_site.each_context(request),
            "opts": self.model._meta,
            "original": charge_type,
            "title": "Преглед на разпределението",
            "month": month,
        }
        try:
            year, mon = Period.parse(month)
        except ValueError as exc:
            context["error"] = str(exc)
            return TemplateResponse(request, "admin/billing/chargetype/allocation.html", context)
        period = Period(year=year, month=mon)
        context["due"] = is_due(charge_type, period)
        context["period"] = period
        try:
            lines = allocate(charge_type)
        except CalculationError as exc:
            context["error"] = str(exc)
        else:
            context["lines"] = lines
            context["total"] = sum((line.amount for line in lines), 0)
        return TemplateResponse(request, "admin/billing/chargetype/allocation.html", context)


def _pivot(result):
    """Rows are units, columns are the charge types that have lines; no arithmetic in templates."""
    types = []
    seen = set()
    for line in result.lines:
        if line.charge_type.pk not in seen:
            seen.add(line.charge_type.pk)
            types.append(line.charge_type)
    rows = {}
    for line in result.lines:
        row = rows.setdefault(line.unit.pk, {"unit": line.unit, "cells": {}, "total": 0})
        row["cells"][line.charge_type.pk] = line
        row["total"] += line.amount
    table = []
    for row in rows.values():
        row["cells"] = [row["cells"].get(ct.pk) for ct in types]
        table.append(row)
    type_totals = dict((ct.pk, total) for ct, total in result.type_totals)
    return {
        "types": types,
        "rows": table,
        "type_totals": [type_totals[ct.pk] for ct in types],
    }


period_closed_column = bool_status_column(
    "is_closed",
    "Статус",
    true=("затворен", "danger"),
    false=("отворен", "success"),
)


@admin.register(Period)
class PeriodAdmin(ModelAdmin):
    list_display = ("__str__", period_closed_column, "charge_count")
    list_filter = ("is_closed",)
    change_list_template = "admin/billing/period/change_list.html"
    actions = ("close_periods", "open_periods")

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(_charge_count=Count("charges"))

    @admin.display(description="Начисления", ordering="_charge_count")
    def charge_count(self, obj):
        return obj._charge_count

    def has_delete_permission(self, request, obj=None):
        if obj is not None and obj.is_closed:
            return False
        return super().has_delete_permission(request, obj)

    def get_readonly_fields(self, request, obj=None):
        if obj is not None:
            return ("is_closed", "year", "month")
        return ("is_closed",)

    def _set_closed(self, request, queryset, value):
        with transaction.atomic():
            selected = list(queryset.values_list("pk", flat=True))
            ids = list(
                Period.objects.select_for_update()
                .filter(pk__in=selected)
                .order_by("pk")
                .values_list("pk", flat=True)
            )
            Period.objects.filter(pk__in=ids).update(is_closed=value)
        word = "затворени" if value else "отворени"
        messages.success(request, f"Периоди, {word}: {len(ids)}.")

    @admin.action(description="Затвори избраните периоди", permissions=["change"])
    def close_periods(self, request, queryset):
        self._set_closed(request, queryset, True)

    @admin.action(description="Отвори избраните периоди", permissions=["change"])
    def open_periods(self, request, queryset):
        self._set_closed(request, queryset, False)

    def get_urls(self):
        custom = [
            path(
                "generate/",
                self.admin_site.admin_view(self.generate_view),
                name="billing_period_generate",
            ),
        ]
        return custom + super().get_urls()

    def _render_generate(self, request, form, **extra):
        context = {
            **self.admin_site.each_context(request),
            "opts": self.model._meta,
            "title": "Начисли за месец",
            "form": form,
            **extra,
        }
        return TemplateResponse(request, "admin/billing/period/generate.html", context)

    def _preview(self, request, building, month, warning=None):
        year, mon = Period.parse(month)
        period = Period.objects.filter(year=year, month=mon).first() or Period(year=year, month=mon)
        try:
            result = generate_charges(building, period, dry_run=True)
        except BillingError as exc:
            return self._render_generate(
                request,
                GenerateChargesForm(initial={"building": building, "month": month}),
                error=str(exc),
            )
        form = GenerateChargesForm(initial={"building": building, "month": month})
        return self._render_generate(
            request,
            form,
            result=result,
            pivot=_pivot(result),
            month=month,
            building=building,
            warning=warning,
        )

    def generate_view(self, request):
        if not request.user.has_perms(("billing.add_charge", "billing.add_period")):
            raise PermissionDenied
        initial = {}
        if Building.objects.count() == 1:
            initial["building"] = Building.objects.first()
        initial["month"] = f"{timezone.localdate():%Y-%m}"
        form = GenerateChargesForm(initial=initial)
        if request.method == "POST":
            form = GenerateChargesForm(request.POST)
            action = request.POST.get("action")
            if form.is_valid() and action in ("preview", "confirm"):
                building = form.cleaned_data["building"]
                month = form.cleaned_data["month"]
                if action == "preview":
                    return self._preview(request, building, month)
                year, mon = Period.parse(month)
                period = Period.objects.filter(year=year, month=mon).first() or Period(
                    year=year, month=mon
                )
                try:
                    result = generate_charges(
                        building,
                        period,
                        dry_run=False,
                        expected_fingerprint=request.POST.get("fingerprint", ""),
                    )
                except PreviewStaleError as exc:
                    return self._preview(request, building, month, warning=str(exc))
                except BillingError as exc:
                    return self._render_generate(request, form, error=str(exc))
                messages.success(
                    request, f"Записани {result.created} задължения за {result.period}."
                )
                url = reverse("admin:billing_charge_changelist")
                return redirect(f"{url}?period__id__exact={result.period.pk}")
        return self._render_generate(request, form)


charge_amount_column = money_column("amount", "Сума")
charge_due_date_column = date_column("due_date", "Падеж")


@admin.register(Charge)
class ChargeAdmin(ModelAdmin):
    list_display = (
        "unit",
        "period",
        "charge_type",
        "fund",
        charge_amount_column,
        charge_due_date_column,
        "basis",
    )
    list_filter = (
        "period",
        "charge_type__fund",
        "charge_type",
        ("unit", admin.RelatedOnlyFieldListFilter),
    )
    search_fields = ("unit__number", "charge_type__name")
    list_select_related = ("unit__entrance", "period", "charge_type__fund")

    @admin.display(description="Фонд", ordering="charge_type__fund__name")
    def fund(self, obj):
        return obj.charge_type.fund

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
