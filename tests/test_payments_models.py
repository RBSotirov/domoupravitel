from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.core.checks import run_checks
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from apps.billing.models import Period
from apps.payments.models import Payment, PaymentAllocation, ReceiptSettings
from apps.registry.models import Building

pytestmark = pytest.mark.usefixtures("fixed_today")

D = Decimal


def test_payments_system_checks_clean():
    assert run_checks() == []


def _kwargs(building, unit, **extra):
    base = {
        "building": building,
        "unit": unit,
        "paid_on": date(2026, 2, 5),
        "amount": D("10.00"),
        "method": "bank",
    }
    return {**base, **extra}


@pytest.mark.parametrize(
    "extra",
    [
        {"amount": D("0.00")},
        {"amount": D("-1.00")},
        {"method": "cash"},  # cash needs a receipt number
        {"receipt_number": "2026-0001", "receipt_year": 2026, "receipt_seq": 1},  # bank has none
        {"is_cancelled": True},  # no cancelled_at and no reason
    ],
)
def test_payment_constraints(building, make_unit, extra):
    unit = make_unit()
    with pytest.raises(IntegrityError), transaction.atomic():
        Payment.objects.create(**_kwargs(building, unit, **extra))


def test_receipt_unique_constraint(building, make_unit):
    unit = make_unit()
    cash = {"method": "cash", "receipt_year": 2026, "receipt_seq": 1, "receipt_number": "2026-0001"}
    Payment.objects.create(**_kwargs(building, unit, **cash))
    with pytest.raises(IntegrityError), transaction.atomic():
        Payment.objects.create(**_kwargs(building, unit, **cash))


def test_allocation_amount_positive_and_unique(building, make_unit, make_charge, make_charge_type):
    unit = make_unit()
    charge = make_charge(unit, (2026, 1), make_charge_type(), D("10.00"), date(2026, 1, 10))
    payment = Payment.objects.create(**_kwargs(building, unit))
    with pytest.raises(IntegrityError), transaction.atomic():
        PaymentAllocation.objects.create(payment=payment, charge=charge, amount=D("0.00"))
    PaymentAllocation.objects.create(payment=payment, charge=charge, amount=D("5.00"))
    with pytest.raises(IntegrityError), transaction.atomic():
        PaymentAllocation.objects.create(payment=payment, charge=charge, amount=D("5.00"))


def test_receipt_settings_start_number_requires_year(building):
    with pytest.raises(ValidationError) as caught:
        ReceiptSettings(building=building, start_number=57).clean()
    assert "start_year" in caught.value.message_dict
    ReceiptSettings(building=building, start_number=57, start_year=2026).clean()
    ReceiptSettings(building=building).clean()


@pytest.mark.parametrize("case", ["other_building", "future", "closed"])
def test_payment_clean_errors(building, make_unit, fixed_today, case):
    unit = make_unit()
    kwargs = _kwargs(building, unit)
    expected = {"other_building": "unit", "future": "paid_on", "closed": "paid_on"}[case]
    if case == "other_building":
        other = Building.objects.create(name="Друг блок", address="ул. Друга 2")
        kwargs["building"] = other
    elif case == "future":
        kwargs["paid_on"] = fixed_today + timedelta(days=1)
    else:
        Period.objects.create(year=2026, month=2, is_closed=True)
    with pytest.raises(ValidationError) as caught:
        Payment(**kwargs).clean()
    assert list(caught.value.message_dict) == [expected]


def test_payment_clean_ok_and_skips_missing_fields(building, make_unit):
    Payment(**_kwargs(building, make_unit())).clean()
    Payment().clean()
