import random
from datetime import date
from decimal import Decimal

import pytest
from django.db.models import Sum

from apps.billing.models import Charge, Period
from apps.billing.services import generate_charges
from apps.payments.models import Payment, PaymentAllocation, allocation_date
from apps.payments.services import allocate_unit, cancel_payment, oldest_first

pytestmark = pytest.mark.usefixtures("fixed_today")

D = Decimal


def _allocations():
    return {(a.payment_id, a.charge_id): a.amount for a in PaymentAllocation.objects.all()}


@pytest.mark.parametrize(
    ("payments", "expected", "advance"),
    [
        # charges C1 10.00 (01-10), C2 10.00 (02-10), C3 0.00 (03-10, skipped)
        ([D("20.00")], {(0, 0): D("10.00"), (0, 1): D("10.00")}, D("0.00")),
        ([D("15.00")], {(0, 0): D("10.00"), (0, 1): D("5.00")}, D("0.00")),
        ([D("25.00")], {(0, 0): D("10.00"), (0, 1): D("10.00")}, D("5.00")),
        # 5 -> C1 5; then 12 -> C1 5 (10 - 5) and C2 7
        (
            [D("5.00"), D("12.00")],
            {(0, 0): D("5.00"), (1, 0): D("5.00"), (1, 1): D("7.00")},
            D("0.00"),
        ),
    ],
)
def test_allocate_table(
    make_unit, make_charge, make_charge_type, make_payment, payments, expected, advance
):
    unit = make_unit()
    ct = make_charge_type()
    charges = [
        make_charge(unit, (2026, 1), ct, D("10.00"), date(2026, 1, 10)),
        make_charge(unit, (2026, 2), ct, D("10.00"), date(2026, 2, 10)),
        make_charge(unit, (2026, 3), ct, D("0.00"), date(2026, 3, 10)),
    ]
    made = [make_payment(unit, amount, date(2026, 3, 1 + i)) for i, amount in enumerate(payments)]
    assert _allocations() == {
        (made[p].pk, charges[c].pk): amount for (p, c), amount in expected.items()
    }
    again = allocate_unit(unit)
    assert (again.created, again.increased, again.advance) == (0, 0, advance)


def test_allocate_oldest_first_multi_fund(make_unit, make_charge, make_charge_type, make_payment):
    unit = make_unit()
    first, second = make_charge_type(), make_charge_type()
    # Equal due dates: the period decides, then the charge type pk.
    late = make_charge(unit, (2026, 2), first, D("10.00"), date(2026, 2, 10))
    b = make_charge(unit, (2026, 1), second, D("10.00"), date(2026, 2, 10))
    a = make_charge(unit, (2026, 1), first, D("10.00"), date(2026, 2, 10))
    payment = make_payment(unit, D("25.00"), date(2026, 3, 1))
    assert _allocations() == {
        (payment.pk, a.pk): D("10.00"),
        (payment.pk, b.pk): D("10.00"),
        (payment.pk, late.pk): D("5.00"),
    }


def test_allocate_idempotent(make_unit, make_charge, make_charge_type, make_payment):
    unit = make_unit()
    make_charge(unit, (2026, 1), make_charge_type(), D("10.00"), date(2026, 1, 10))
    make_payment(unit, D("4.00"), date(2026, 1, 20))
    before = _allocations()
    result = allocate_unit(unit)
    assert (result.created, result.increased, result.allocated) == (0, 0, D("0.00"))
    assert _allocations() == before


def test_allocation_invariants(make_unit, make_charge, make_charge_type, make_payment):
    rng = random.Random(7)
    ct = make_charge_type()
    units = [make_unit() for _ in range(3)]
    for unit in units:
        for month in range(1, 5):
            amount = D(rng.randint(1, 5000)) / 100
            make_charge(unit, (2026, month), ct, amount.quantize(D("0.01")), date(2026, month, 10))
        for day in range(1, 5):
            amount = (D(rng.randint(1, 6000)) / 100).quantize(D("0.01"))
            make_payment(unit, amount, date(2026, 5, day))
    for payment in Payment.objects.annotate(total=Sum("allocations__amount")):
        assert (payment.total or D("0.00")) <= payment.amount
    for charge in Charge.objects.annotate(total=Sum("allocations__amount")):
        assert (charge.total or D("0.00")) <= charge.amount


def test_advance_applied_after_generate_charges(
    building, make_unit, make_charge_type, make_payment
):
    unit = make_unit()
    make_charge_type(amount=D("10.00"))
    payment = make_payment(unit, D("30.00"), date(2026, 12, 15))
    assert not PaymentAllocation.objects.exists()
    generate_charges(building, Period(year=2027, month=2), dry_run=False)
    allocation = PaymentAllocation.objects.get()
    assert (allocation.payment_id, allocation.amount) == (payment.pk, D("10.00"))
    assert allocate_unit(unit).advance == D("20.00")


def test_dry_run_allocates_nothing(building, make_unit, make_charge_type, make_payment):
    unit = make_unit()
    make_charge_type(amount=D("10.00"))
    make_payment(unit, D("30.00"), date(2026, 12, 15))
    generate_charges(building, Period(year=2027, month=2), dry_run=True)
    assert not PaymentAllocation.objects.exists()


def test_allocation_to_closed_period_charge_allowed(
    make_unit, make_charge, make_charge_type, make_payment
):
    unit = make_unit()
    charge = make_charge(unit, (2026, 1), make_charge_type(), D("10.00"), date(2026, 1, 10))
    Period.objects.filter(year=2026, month=1).update(is_closed=True)
    payment = make_payment(unit, D("10.00"), date(2026, 3, 1))
    assert _allocations() == {(payment.pk, charge.pk): D("10.00")}


def test_cancel_reallocates(make_unit, make_charge, make_charge_type, make_payment):
    unit = make_unit()
    charge = make_charge(unit, (2026, 1), make_charge_type(), D("10.00"), date(2026, 1, 10))
    p1 = make_payment(unit, D("5.00"), date(2026, 1, 20))
    p2 = make_payment(unit, D("20.00"), date(2026, 1, 25))
    # P1 -> C1 5, P2 -> C1 5 and 15 advance
    assert _allocations() == {(p1.pk, charge.pk): D("5.00"), (p2.pk, charge.pk): D("5.00")}
    cancel_payment(p1, user=None, reason="грешка")
    # P2 now covers all of C1; advance is 20 - 10
    assert _allocations() == {(p2.pk, charge.pk): D("10.00")}
    assert PaymentAllocation.objects.filter(payment=p2).count() == 1
    assert allocate_unit(unit).advance == D("10.00")


def test_cancel_moves_money_to_oldest_charge(
    make_unit, make_charge, make_charge_type, make_payment
):
    unit = make_unit()
    ct = make_charge_type()
    c1 = make_charge(unit, (2026, 1), ct, D("10.00"), date(2026, 1, 10))
    make_charge(unit, (2026, 2), ct, D("10.00"), date(2026, 2, 10))
    p1 = make_payment(unit, D("10.00"), date(2026, 1, 5))
    p2 = make_payment(unit, D("10.00"), date(2026, 1, 20))
    cancel_payment(p1, user=None, reason="грешка")
    assert _allocations() == {(p2.pk, c1.pk): D("10.00")}


def test_late_older_charge_takes_oldest_first(
    make_unit, make_charge, make_charge_type, make_payment
):
    unit = make_unit()
    ct = make_charge_type()
    c2 = make_charge(unit, (2026, 2), ct, D("10.00"), date(2026, 2, 10))
    payment = make_payment(unit, D("10.00"), date(2026, 2, 15))
    assert _allocations() == {(payment.pk, c2.pk): D("10.00")}
    c1 = make_charge(unit, (2026, 1), ct, D("10.00"), date(2026, 1, 10))
    allocate_unit(unit)
    assert _allocations() == {(payment.pk, c1.pk): D("10.00")}


@pytest.mark.parametrize(
    ("paid_on", "period", "expected"),
    [
        (date(2026, 1, 20), (2026, 1), date(2026, 1, 20)),  # same month: the payment date
        (date(2026, 1, 20), (2026, 3), date(2026, 3, 1)),  # advance: first day of the period
        (date(2026, 5, 2), (2026, 1), date(2026, 5, 2)),  # late payment for an old charge
    ],
)
def test_allocated_on_rule(paid_on, period, expected):
    assert allocation_date(paid_on, *period) == expected


@pytest.mark.parametrize(
    ("payments", "charges", "target", "leftover"),
    [
        ([(1, D("5.00"))], [(7, D("10.00"))], {(1, 7): D("5.00")}, D("0.00")),
        ([(1, D("25.00"))], [(7, D("10.00"))], {(1, 7): D("10.00")}, D("15.00")),
        (
            [(1, D("5.00")), (2, D("12.00"))],
            [(7, D("10.00")), (8, D("10.00"))],
            {(1, 7): D("5.00"), (2, 7): D("5.00"), (2, 8): D("7.00")},
            D("0.00"),
        ),
        ([], [(7, D("10.00"))], {}, D("0.00")),
        ([(1, D("3.00"))], [], {}, D("3.00")),
    ],
)
def test_oldest_first_pure(payments, charges, target, leftover):
    assert oldest_first(payments, charges) == (target, leftover)


def test_allocate_unit_stamps_allocated_on(make_unit, make_charge, make_charge_type, make_payment):
    unit = make_unit()
    ct = make_charge_type()
    make_charge(unit, (2026, 1), ct, D("10.00"), date(2026, 1, 10))
    make_charge(unit, (2026, 3), ct, D("10.00"), date(2026, 3, 10))
    make_payment(unit, D("20.00"), date(2026, 1, 20))
    assert sorted(PaymentAllocation.objects.values_list("allocated_on", flat=True)) == [
        date(2026, 1, 20),
        date(2026, 3, 1),
    ]
