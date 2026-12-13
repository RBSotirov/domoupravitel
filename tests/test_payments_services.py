from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.db import DatabaseError
from django.db.models import QuerySet

from apps.billing.models import Period
from apps.payments import services
from apps.payments.models import Payment, PaymentAllocation, ReceiptSettings
from apps.payments.services import PaymentError, cancel_payment, record_payment
from apps.registry.models import Building, Entrance, Unit

pytestmark = pytest.mark.usefixtures("fixed_today")

D = Decimal


def test_record_payment_assigns_building_and_allocates(
    building, make_unit, make_charge, make_charge_type, make_payment
):
    unit = make_unit()
    charge = make_charge(unit, (2026, 1), make_charge_type(), D("10.00"), date(2026, 1, 10))
    payment = make_payment(unit, D("15.00"), date(2026, 2, 1), method="cash")
    assert payment.building == building
    assert payment.receipt_number == "2026-0001"
    assert PaymentAllocation.objects.get().charge == charge


def test_payment_other_building_refused(make_unit):
    unit = make_unit()
    other = Building.objects.create(name="Друг блок", address="ул. Друга 2")
    payment = Payment(building=other, unit=unit, paid_on=date(2026, 2, 1), amount=D("5.00"))
    with pytest.raises(PaymentError, match="друга сграда"):
        record_payment(payment, user=None)


def test_closed_period_refused(make_unit, make_payment):
    Period.objects.create(year=2026, month=3, is_closed=True)
    with pytest.raises(PaymentError, match="03.2026 е затворен"):
        make_payment(make_unit(), D("5.00"), date(2026, 3, 4))


def test_record_payment_rechecks_closed_period(make_unit):
    # The form check is skipped here, only the locked re-check in the service can refuse.
    Period.objects.create(year=2026, month=3, is_closed=True)
    payment = Payment(unit=make_unit(), paid_on=date(2026, 3, 4), amount=D("5.00"), method="bank")
    with pytest.raises(PaymentError):
        record_payment(payment, user=None)
    assert not Payment.objects.exists()


def test_cancel_requires_reason(make_unit, make_payment):
    payment = make_payment(make_unit(), D("5.00"), date(2026, 2, 1))
    for reason in ("", "   "):
        with pytest.raises(PaymentError, match="причина"):
            cancel_payment(payment, user=None, reason=reason)
    assert not Payment.objects.get().is_cancelled


def test_cancel_twice_refused(make_unit, make_payment):
    payment = make_payment(make_unit(), D("5.00"), date(2026, 2, 1))
    cancelled = cancel_payment(payment, user=None, reason="грешка")
    assert cancelled.is_cancelled and cancelled.cancelled_at and cancelled.cancel_reason == "грешка"
    with pytest.raises(PaymentError, match="вече е анулирано"):
        cancel_payment(Payment.objects.get(), user=None, reason="пак")


def test_cancel_in_closed_period_refused(make_unit, make_payment):
    payment = make_payment(make_unit(), D("5.00"), date(2026, 2, 1))
    Period.objects.filter(year=2026, month=2).update(is_closed=True)
    with pytest.raises(PaymentError, match="затворен"):
        cancel_payment(payment, user=None, reason="грешка")
    assert not Payment.objects.get().is_cancelled


@pytest.mark.parametrize("case", ["closed", "other_building", "future", "zero"])
def test_refusals_write_nothing(make_unit, fixed_today, case):
    unit = make_unit()
    kwargs = {"unit": unit, "paid_on": date(2026, 2, 1), "amount": D("5.00")}
    if case == "closed":
        Period.objects.create(year=2026, month=2, is_closed=True)
    elif case == "other_building":
        kwargs["building"] = Building.objects.create(name="Друг блок", address="ул. Друга 2")
    elif case == "future":
        kwargs["paid_on"] = fixed_today + timedelta(days=1)
    else:
        kwargs["amount"] = D("0.00")
    with pytest.raises(PaymentError):
        record_payment(Payment(**kwargs), user=None)
    assert not Payment.objects.exists()
    assert not PaymentAllocation.objects.exists()


def test_record_payment_atomic_on_allocation_error(make_unit, monkeypatch):
    def broken(unit):
        raise DatabaseError("boom")

    monkeypatch.setattr(services, "allocate_unit", broken)
    payment = Payment(unit=make_unit(), paid_on=date(2026, 2, 1), amount=D("5.00"), method="cash")
    with pytest.raises(PaymentError, match="Опитайте отново"):
        record_payment(payment, user=None)
    assert not Payment.objects.exists()


def test_record_payment_takes_locks(make_unit, monkeypatch):
    calls = []
    original = QuerySet.select_for_update

    def spy(self, *args, **kwargs):
        calls.append(self.model)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(QuerySet, "select_for_update", spy)
    payment = Payment(unit=make_unit(), paid_on=date(2026, 2, 1), amount=D("5.00"))
    record_payment(payment, user=None)
    assert calls == [Building, Period, Unit]


def test_check_period_open_creates_missing_period(db):
    services.check_period_open(date(2026, 5, 1), lock=False)
    assert not Period.objects.exists()
    services.check_period_open(date(2026, 5, 1), lock=True)
    assert not Period.objects.get(year=2026, month=5).is_closed


@pytest.mark.parametrize(
    ("settings", "payments", "expected"),
    [
        (None, [(2026, 2, "cash"), (2026, 3, "cash")], ["2026-0001", "2026-0002"]),
        (None, [(2026, 12, "cash"), (2027, 1, "cash")], ["2026-0001", "2027-0001"]),
        ({"prefix": "КВ-"}, [(2026, 2, "cash")], ["КВ-2026-0001"]),
        (
            {"start_year": 2026, "start_number": 57},
            [(2026, 2, "cash"), (2026, 3, "cash"), (2027, 1, "cash")],
            ["2026-0057", "2026-0058", "2027-0001"],
        ),
        (None, [(2026, 2, "bank"), (2026, 3, "cash")], ["", "2026-0001"]),
    ],
)
def test_receipt_numbering_table(building, make_unit, make_payment, settings, payments, expected):
    if settings is not None:
        ReceiptSettings.objects.create(building=building, **settings)
    unit = make_unit()
    numbers = [
        make_payment(unit, D("1.00"), date(year, month, 5), method=method).receipt_number
        for year, month, method in payments
    ]
    assert numbers == expected


def test_receipt_not_reused_after_cancel(make_unit, make_payment):
    unit = make_unit()
    first = make_payment(unit, D("1.00"), date(2026, 2, 5), method="cash")
    cancel_payment(first, user=None, reason="грешка")
    second = make_payment(unit, D("1.00"), date(2026, 2, 6), method="cash")
    assert (first.receipt_number, second.receipt_number) == ("2026-0001", "2026-0002")


def test_receipt_numbers_are_per_building(building, make_unit, make_payment):
    other = Building.objects.create(name="Друг блок", address="ул. Друга 2")
    other_unit = Unit.objects.create(
        entrance=Entrance.objects.create(building=other, name="А"),
        number="1",
        floor=1,
        kind="apartment",
        area_m2=D("50.00"),
        ideal_share_pct=D("1.0000"),
    )
    one = make_payment(make_unit(), D("1.00"), date(2026, 2, 5), method="cash")
    two = make_payment(other_unit, D("1.00"), date(2026, 2, 5), method="cash")
    assert one.receipt_number == two.receipt_number == "2026-0001"
