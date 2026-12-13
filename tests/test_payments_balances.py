from datetime import date
from decimal import Decimal

import pytest

from apps.payments.balances import (
    building_balances,
    dashboard,
    debtors,
    fund_collections,
    unit_balance,
    unit_statement,
)
from apps.payments.services import cancel_payment
from apps.registry.models import Occupancy

pytestmark = pytest.mark.usefixtures("fixed_today")

D = Decimal


@pytest.fixture
def scenario(make_unit, make_charge, make_charge_type, make_payment):
    """Charges C1 100.00 (01-10), C2 50.00 (02-10), C3 70.00 (03-10).

    Payments P1 120.00 on 01-20 -> C1 100 and C2 20; P2 10.00 on 02-15 -> C2 10.
    """
    unit = make_unit()
    ct = make_charge_type()
    make_charge(unit, (2026, 1), ct, D("100.00"), date(2026, 1, 10))
    make_charge(unit, (2026, 2), ct, D("50.00"), date(2026, 2, 10))
    make_charge(unit, (2026, 3), ct, D("70.00"), date(2026, 3, 10))
    make_payment(unit, D("120.00"), date(2026, 1, 20))
    make_payment(unit, D("10.00"), date(2026, 2, 15))
    return unit


@pytest.mark.parametrize(
    ("as_of", "charged", "paid", "advance", "due", "overdue", "oldest", "days_late"),
    [
        # before any payment: only C1, overdue since 01-10
        (date(2026, 1, 15), "100.00", "0.00", "0.00", "100.00", "100.00", date(2026, 1, 10), 5),
        # P1 120 counted, C2 not yet a counted period: applied 100, advance 20
        (date(2026, 1, 31), "100.00", "120.00", "20.00", "0.00", "0.00", None, None),
        # C1+C2 = 150, paid 130 = applied 130, C2 open 20 (due 02-10)
        (date(2026, 2, 28), "150.00", "130.00", "0.00", "20.00", "20.00", date(2026, 2, 10), 18),
        # C3 (70) is counted but not overdue on 03-09; 02-10 -> 03-09 is 27 days
        (date(2026, 3, 9), "220.00", "130.00", "0.00", "90.00", "20.00", date(2026, 2, 10), 27),
        (date(2026, 3, 11), "220.00", "130.00", "0.00", "90.00", "90.00", date(2026, 2, 10), 29),
    ],
)
def test_unit_balance_table(
    scenario, as_of, charged, paid, advance, due, overdue, oldest, days_late
):
    balance = unit_balance(scenario, as_of)
    assert (balance.charged, balance.paid, balance.advance) == (D(charged), D(paid), D(advance))
    assert (balance.due, balance.overdue) == (D(due), D(overdue))
    assert (balance.oldest_unpaid_due, balance.days_late) == (oldest, days_late)
    assert balance.charged - balance.paid + balance.advance == balance.due


def test_building_balances_match_unit_balance(scenario, make_unit, building):
    make_unit()
    as_of = date(2026, 3, 11)
    rows = building_balances(building, as_of)
    assert len(rows) == 2
    by_unit = {row.unit.pk: row for row in rows}
    assert by_unit[scenario.pk] == unit_balance(scenario, as_of)


def test_cancelled_payment_not_counted(make_unit, make_charge, make_charge_type, make_payment):
    unit = make_unit()
    make_charge(unit, (2026, 1), make_charge_type(), D("10.00"), date(2026, 1, 10))
    payment = make_payment(unit, D("10.00"), date(2026, 1, 12))
    cancel_payment(payment, user=None, reason="грешка")
    balance = unit_balance(unit, date(2026, 2, 1))
    assert (balance.paid, balance.advance, balance.due) == (D("0.00"), D("0.00"), D("10.00"))


def test_fund_collections_sum_to_paid(make_unit, make_charge, make_charge_type, make_payment):
    unit = make_unit()
    t1, t2 = make_charge_type(), make_charge_type()
    make_charge(unit, (2026, 1), t1, D("100.00"), date(2026, 1, 10))
    make_charge(unit, (2026, 1), t2, D("50.00"), date(2026, 1, 20))
    make_payment(unit, D("120.00"), date(2026, 1, 25))  # t1 100, t2 20
    report = fund_collections(unit.entrance.building, date(2026, 1, 1), date(2026, 1, 31))
    amounts = {row.fund.pk: (row.period_amount, row.total_amount) for row in report.rows}
    assert amounts == {
        t1.fund.pk: (D("100.00"), D("100.00")),
        t2.fund.pk: (D("20.00"), D("20.00")),
    }
    assert report.unallocated_period == D("0.00")
    assert report.paid_period == D("120.00")


def test_unallocated_advance_separate(make_unit, make_charge, make_charge_type, make_payment):
    unit = make_unit()
    t1, t2 = make_charge_type(), make_charge_type()
    make_charge(unit, (2026, 1), t1, D("100.00"), date(2026, 1, 10))
    make_charge(unit, (2026, 1), t2, D("50.00"), date(2026, 1, 20))
    make_payment(unit, D("120.00"), date(2026, 1, 25))
    make_payment(unit, D("60.00"), date(2026, 2, 10))  # t2 30, advance 30
    report = fund_collections(unit.entrance.building, date(2026, 2, 1), date(2026, 2, 28))
    amounts = {row.fund.pk: (row.period_amount, row.total_amount) for row in report.rows}
    assert amounts[t1.fund.pk] == (D("0.00"), D("100.00"))
    assert amounts[t2.fund.pk] == (D("30.00"), D("50.00"))
    assert (report.paid_period, report.unallocated_period) == (D("60.00"), D("30.00"))
    assert (report.paid_total, report.unallocated_total) == (D("180.00"), D("30.00"))
    funds = sum((row.period_amount for row in report.rows), D("0.00"))
    assert funds + report.unallocated_period == report.paid_period


def test_debtors_overdue_vs_date(make_unit, make_charge, make_charge_type):
    unit = make_unit()
    make_charge(unit, (2026, 2), make_charge_type(), D("12.34"), date(2026, 2, 10))
    building = unit.entrance.building
    assert debtors(building, date(2026, 2, 10))[0] == []
    rows, total = debtors(building, date(2026, 2, 11))
    assert [r.balance.unit for r in rows] == [unit]
    assert total == D("12.34")


def test_debtors_owners_on_date(make_unit, make_person, make_charge, make_charge_type):
    unit = make_unit()
    old, new = make_person(full_name="Иван Тестов"), make_person(full_name="Мария Тестова")
    Occupancy.objects.create(
        unit=unit,
        person=old,
        role="owner",
        valid_from=date(2025, 1, 1),
        valid_to=date(2026, 2, 28),
    )
    Occupancy.objects.create(unit=unit, person=new, role="owner", valid_from=date(2026, 3, 1))
    make_charge(unit, (2026, 2), make_charge_type(), D("10.00"), date(2026, 2, 10))
    building = unit.entrance.building
    assert debtors(building, date(2026, 2, 20))[0][0].owners == ["Иван Тестов"]
    assert debtors(building, date(2026, 3, 15))[0][0].owners == ["Мария Тестова"]


def test_debtors_sorted_and_total(make_unit, make_charge, make_charge_type):
    u1, u2, u3 = make_unit(), make_unit(), make_unit()
    ct = make_charge_type()
    for unit, amount in ((u1, "50.00"), (u2, "80.00"), (u3, "80.00")):
        make_charge(unit, (2026, 2), ct, D(amount), date(2026, 2, 10))
    rows, total = debtors(u1.entrance.building, date(2026, 3, 1))
    assert [r.balance.unit for r in rows] == [u2, u3, u1]
    assert total == D("210.00")


def test_dashboard_matches_balances(
    make_unit, make_charge, make_charge_type, make_payment, fixed_today
):
    u1, u2 = make_unit(), make_unit()
    ct = make_charge_type()
    for unit in (u1, u2):
        make_charge(unit, (2026, 2), ct, D("100.00"), date(2026, 2, 10))
    make_payment(u1, D("50.00"), date(2026, 2, 12))
    building = u1.entrance.building
    report = dashboard(building, 2026, 2, fixed_today)
    assert (report.charged, report.collected) == (D("200.00"), D("50.00"))
    assert report.rate_pct == D("25.0")
    rows = [b for b in building_balances(building, date(2026, 2, 28)) if b.overdue > 0]
    assert report.debtors_count == len(rows) == 2
    assert report.overdue_total == sum((b.overdue for b in rows), D("0.00")) == D("150.00")
    assert report.funds.paid_period == report.collected
    assert dashboard(building, 2026, 5, fixed_today).rate_pct is None


def test_dashboard_rate_half(make_unit, make_charge, make_charge_type, make_payment, fixed_today):
    unit = make_unit()
    make_charge(unit, (2026, 2), make_charge_type(), D("100.00"), date(2026, 2, 10))
    make_payment(unit, D("50.00"), date(2026, 2, 12))
    assert dashboard(unit.entrance.building, 2026, 2, fixed_today).rate_pct == D("50.0")


def test_statement_contains_only_unit(
    make_unit, make_charge, make_charge_type, make_payment, make_person
):
    unit, other = make_unit(), make_unit()
    ct = make_charge_type()
    make_charge(unit, (2026, 1), ct, D("100.00"), date(2026, 1, 10))
    make_charge(unit, (2026, 2), ct, D("50.00"), date(2026, 2, 10))
    make_charge(other, (2026, 1), ct, D("999.00"), date(2026, 1, 10))
    make_payment(unit, D("120.00"), date(2026, 1, 20))
    make_payment(other, D("500.00"), date(2026, 1, 21))
    wrong = make_payment(unit, D("7.00"), date(2026, 1, 22))
    cancel_payment(wrong, user=None, reason="грешка")
    statement = unit_statement(unit, date(2026, 3, 1), date(2026, 3, 2))
    assert [(line.kind, line.date) for line in statement.lines] == [
        ("charge", date(2026, 1, 10)),
        ("payment", date(2026, 1, 20)),
        ("cancelled", date(2026, 1, 22)),
        ("charge", date(2026, 2, 10)),
    ]
    # debit - credit running: 100, -20, -20 (cancelled has no amount), 30
    assert [line.running for line in statement.lines] == [
        D("100.00"),
        D("-20.00"),
        D("-20.00"),
        D("30.00"),
    ]
    assert statement.final_saldo == D("30.00")
    assert statement.final_saldo == statement.balance.due - statement.balance.advance
    assert statement.generated_on == date(2026, 3, 2)
    assert "999.00" not in " ".join(str(line.debit) for line in statement.lines)
