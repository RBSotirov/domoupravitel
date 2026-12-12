from datetime import date
from decimal import Decimal

import pytest

from apps.billing.models import Charge, Period
from apps.billing.services import (
    BillingError,
    PeriodClosedError,
    PreviewStaleError,
    create_default_funds,
    fund_min_warnings,
    generate_charges,
)

D = Decimal


@pytest.fixture
def jan():
    return Period(year=2027, month=1)


def test_generate_creates_charges_and_period(building, make_unit, make_charge_type, jan):
    make_unit()
    make_unit()
    make_charge_type(amount=D("10.00"))
    result = generate_charges(building, jan, dry_run=False)
    assert result.created == 2
    assert Charge.objects.count() == 2
    assert Period.objects.get(year=2027, month=1)
    assert result.grand_total == D("20.00")


def test_generate_idempotent(building, make_unit, make_charge_type, jan):
    make_unit()
    make_charge_type()
    generate_charges(building, jan, dry_run=False)
    again = generate_charges(building, Period(year=2027, month=1), dry_run=False)
    assert again.created == 0
    assert Charge.objects.count() == 1
    assert [line.status for line in again.lines] == ["exists"]


def test_generate_reports_mismatch_without_update(building, make_unit, make_charge_type, jan):
    make_unit()
    ct = make_charge_type(amount=D("10.00"))
    generate_charges(building, jan, dry_run=False)
    type(ct).objects.filter(pk=ct.pk).update(amount=D("12.00"))
    result = generate_charges(building, jan, dry_run=False)
    assert result.created == 0
    [line] = result.mismatches
    assert (line.amount, line.existing_amount) == (D("12.00"), D("10.00"))
    assert Charge.objects.get().amount == D("10.00")


def test_generate_dry_run_writes_nothing(building, make_unit, make_charge_type, jan):
    make_unit()
    make_charge_type()
    result = generate_charges(building, jan, dry_run=True)
    assert len(result.new_lines) == 1
    assert Charge.objects.count() == 0
    assert Period.objects.count() == 0


@pytest.mark.parametrize("dry_run", [True, False])
def test_generate_closed_period_refuses(building, make_unit, make_charge_type, jan, dry_run):
    make_unit()
    make_charge_type()
    Period.objects.create(year=2027, month=1, is_closed=True)
    with pytest.raises(PeriodClosedError):
        generate_charges(building, jan, dry_run=dry_run)
    assert Charge.objects.count() == 0


def test_generate_skips_inactive_units_and_types(building, make_unit, make_charge_type, jan):
    make_unit(is_active=False)
    make_charge_type()
    active_unit = make_unit()
    make_charge_type(is_active=False)
    result = generate_charges(building, jan, dry_run=False)
    assert [line.unit for line in result.lines] == [active_unit]


def test_rate_change_does_not_touch_past(building, make_unit, make_charge_type, make_fund):
    make_unit()
    fund = make_fund()
    make_charge_type(fund=fund, name="Стара", amount=D("10.00"), valid_to=date(2027, 1, 31))
    make_charge_type(fund=fund, name="Нова", amount=D("15.00"), valid_from=date(2027, 2, 1))
    jan = Period(year=2027, month=1)
    generate_charges(building, jan, dry_run=False)
    generate_charges(building, Period(year=2027, month=2), dry_run=False)
    assert [c.amount for c in Charge.objects.order_by("period__month")] == [D("10.00"), D("15.00")]
    assert generate_charges(building, jan, dry_run=False).created == 0


def test_generate_refuses_all_on_calc_error(building, make_unit, make_charge_type, jan):
    make_unit(residents_count=0)
    make_charge_type()
    make_charge_type(amount_mode="total", method="per_resident", amount=D("50.00"))
    with pytest.raises(BillingError):
        generate_charges(building, jan, dry_run=False)
    assert Charge.objects.count() == 0
    assert Period.objects.count() == 0
    assert generate_charges(building, jan, dry_run=True).errors


def test_generate_stale_fingerprint_refuses(building, make_unit, make_charge_type, jan):
    make_unit()
    make_charge_type()
    fingerprint = generate_charges(building, jan, dry_run=True).fingerprint
    make_unit()
    with pytest.raises(PreviewStaleError):
        generate_charges(building, jan, dry_run=False, expected_fingerprint=fingerprint)
    assert Charge.objects.count() == 0
    fresh = generate_charges(building, jan, dry_run=True).fingerprint
    assert generate_charges(building, jan, dry_run=False, expected_fingerprint=fresh).created == 2


def test_once_not_charged_twice_after_valid_from_moves(building, make_unit, make_charge_type, jan):
    make_unit()
    ct = make_charge_type(frequency="once", due_day=None, due_date=date(2027, 1, 20))
    generate_charges(building, jan, dry_run=False)
    type(ct).objects.filter(pk=ct.pk).update(valid_from=date(2027, 2, 1))
    result = generate_charges(building, Period(year=2027, month=2), dry_run=False)
    assert result.created == 0
    assert Charge.objects.count() == 1


def test_generate_due_dates(building, make_unit, make_charge_type, jan):
    make_unit()
    monthly = make_charge_type(due_day=10)
    once = make_charge_type(frequency="once", due_day=None, due_date=date(2027, 1, 25))
    generate_charges(building, jan, dry_run=False)
    assert Charge.objects.get(charge_type=monthly).due_date == date(2027, 1, 10)
    assert Charge.objects.get(charge_type=once).due_date == date(2027, 1, 25)


def test_generate_fund_totals(building, make_unit, make_charge_type, make_fund, jan):
    make_unit()
    make_unit()
    a, b = make_fund(), make_fund()
    make_charge_type(fund=a, amount=D("10.00"))
    make_charge_type(fund=a, amount=D("5.00"))
    make_charge_type(fund=b, amount=D("1.00"))
    result = generate_charges(building, jan, dry_run=True)
    totals = {fund.pk: total for fund, total in result.fund_totals}
    assert totals == {a.pk: D("30.00"), b.pk: D("2.00")}


def test_create_default_funds_idempotent(building):
    first = create_default_funds(building)
    second = create_default_funds(building)
    assert [created for _, created in first] == [True] * 3
    assert [created for _, created in second] == [False] * 3
    assert building.funds.count() == 3


@pytest.mark.parametrize(
    "kwargs, minimum, expected_below",
    [
        ({"amount": D("10.00")}, "5.00", 0),
        ({"amount": D("10.00")}, "20.00", 1),
        ({"frequency": "quarterly", "amount": D("30.00")}, "10.00", 0),  # 30 / 3 = 10.00
        ({"frequency": "quarterly", "amount": D("30.00")}, "10.01", 1),
        ({"frequency": "once", "due_day": None, "due_date": date(2027, 1, 5)}, "1.00", 1),
        ({"is_active": False}, "1.00", 1),
        ({"valid_to": date(2026, 12, 31), "valid_from": date(2026, 1, 1)}, "1.00", 1),
        ({}, None, 0),
    ],
)
def test_fund_min_warnings(make_unit, make_charge_type, make_fund, kwargs, minimum, expected_below):
    make_unit()
    fund = make_fund(min_monthly_per_unit=D(minimum) if minimum else None)
    make_charge_type(fund=fund, **kwargs)
    assert len(fund_min_warnings(fund, date(2027, 1, 15))) == expected_below
