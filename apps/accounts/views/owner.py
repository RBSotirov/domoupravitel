from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.views.decorators.cache import never_cache

from apps.payments.models import Payment, PaymentMethod

from .. import owner_data
from ..access import owned_units, owner_building_required, owner_unit_required
from ..forms import OwnerMonthForm


@never_cache
@login_required
def my_units(request):
    today = timezone.localdate()
    units = owned_units(request.user).select_related("entrance__building")
    groups: dict = {}
    for unit in sorted(units, key=lambda u: (u.entrance.building.name, u.entrance.name, u.number)):
        building = unit.entrance.building
        group = groups.setdefault(building.pk, {"building": building, "rows": []})
        group["rows"].append((unit, owner_data.unit_summary(unit, today)))
    return render(request, "accounts/owner/my_units.html", {"groups": list(groups.values())})


@owner_unit_required
@never_cache
def owner_unit(request, unit):
    today = timezone.localdate()
    context = {
        "unit": unit,
        "statement": owner_data.owner_statement(unit, today),
        "receipts": owner_data.cash_receipts(unit),
    }
    return render(request, "accounts/owner/unit.html", context)


@owner_unit_required
@never_cache
def owner_statement_print(request, unit):
    statement = owner_data.owner_statement(unit, timezone.localdate())
    context = {"statement": statement, "generated_on": statement.generated_on}
    return render(request, "accounts/owner/statement_print.html", context)


@owner_unit_required
@never_cache
def owner_receipt(request, unit, payment_id):
    payment = get_object_or_404(Payment, pk=payment_id, unit=unit, method=PaymentMethod.CASH)
    context = {
        "unit": unit,
        "building": unit.entrance.building,
        "receipt": owner_data.owner_receipt(payment),
        "generated_on": timezone.localdate(),
    }
    return render(request, "accounts/owner/receipt.html", context)


@owner_building_required
@never_cache
def owner_building_report(request, building):
    today = timezone.localdate()
    data = request.GET if "month" in request.GET else {"month": f"{today:%Y-%m}"}
    form = OwnerMonthForm(data, today=today)
    report = None
    if form.is_valid():
        year, month = form.cleaned_data["month"]
        report = owner_data.owner_report(building, year, month, today)
    context = {"building": building, "form": form, "report": report}
    return render(request, "accounts/owner/building_report.html", context)
