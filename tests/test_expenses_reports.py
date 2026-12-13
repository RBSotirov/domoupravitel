from dataclasses import fields, is_dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest

from apps.expenses.models import FundOpeningBalance
from apps.expenses.reports import _replay, cash_book, fund_balances, monthly_report
from apps.expenses.services import cancel_expense
from apps.payments.balances import debtors
from apps.payments.models import PaymentAllocation
from apps.payments.services import allocate_unit, cancel_payment

pytestmark = pytest.mark.usefixtures("fixed_today")

D = Decimal
TODAY = date(2027, 6, 30)


@pytest.fixture
def world(
    building,
    make_unit,
    make_charge,
    make_charge_type,
    make_payment,
    make_expense,
    make_category,
):
    """Unit u1 with charges Jan/Feb/Mar for two funds, plus an unpaid second unit u2.

    Charges per month: F1 100.00 (due the 10th), F2 50.00 (due the 20th); u2 owes F1 100.00 for Jan
    and Feb. Opening balance F1 500.00 on 2026-01-01.
    Payments u1: P1 120.00 on 01-25 -> Jan F1 100 + Jan F2 20; P2 100.00 on 02-12 -> Jan F2 30 +
    Feb F1 70. Expenses: E1 F1 40.00 on 01-15; E2 F2 10.00 on 02-05.
    """
    u1, u2 = make_unit(), make_unit()
    ct1, ct2 = make_charge_type(), make_charge_type()
    for month in (1, 2, 3):
        make_charge(u1, (2026, month), ct1, D("100.00"), date(2026, month, 10))
        make_charge(u1, (2026, month), ct2, D("50.00"), date(2026, month, 20))
    for month in (1, 2):
        make_charge(u2, (2026, month), ct1, D("100.00"), date(2026, month, 10))
    FundOpeningBalance.objects.create(fund=ct1.fund, as_of=date(2026, 1, 1), amount=D("500.00"))
    p1 = make_payment(u1, D("120.00"), date(2026, 1, 25))
    p2 = make_payment(u1, D("100.00"), date(2026, 2, 12))
    category = make_category("Ток тест")
    e1 = make_expense(ct1.fund, D("40.00"), date(2026, 1, 15), category=category)
    e2 = make_expense(ct2.fund, D("10.00"), date(2026, 2, 5), category=category)
    return {
        "building": building,
        "u1": u1,
        "u2": u2,
        "f1": ct1.fund,
        "f2": ct2.fund,
        "payments": (p1, p2),
        "expenses": (e1, e2),
        "category": category,
    }


def _report(world, month):
    return monthly_report(world["building"], 2026, month, TODAY)


def _by_fund(report):
    return {row.fund.pk: row for row in report.rows}


@pytest.mark.parametrize(
    ("opening", "payments", "expenses", "as_of", "balance", "advances"),
    [
        (D("50.00"), [], [], date(2026, 1, 31), D("50.00"), D("0.00")),
        (None, [D("60.00")], [], date(2026, 1, 31), D("60.00"), D("0.00")),
        # the charge is 100.00, so 30.00 stays an advance
        (None, [D("130.00")], [], date(2026, 1, 31), D("100.00"), D("30.00")),
        # 20.00 + 100.00 - 30.00
        (D("20.00"), [D("100.00")], [(D("30.00"), None)], date(2026, 1, 31), D("90.00"), 0),
        # cancelled on 02-05: still counted at the end of January
        (None, [D("100.00")], [(D("30.00"), date(2026, 2, 5))], date(2026, 1, 31), D("70.00"), 0),
        # ... and gone by the end of February
        (None, [D("100.00")], [(D("30.00"), date(2026, 2, 5))], date(2026, 2, 28), D("100.00"), 0),
    ],
)
def test_fund_balances_table(
    building,
    make_unit,
    make_charge,
    make_charge_type,
    make_payment,
    make_expense,
    set_now,
    opening,
    payments,
    expenses,
    as_of,
    balance,
    advances,
):
    unit = make_unit()
    ct = make_charge_type()
    make_charge(unit, (2026, 1), ct, D("100.00"), date(2026, 1, 10))
    if opening is not None:
        FundOpeningBalance.objects.create(fund=ct.fund, as_of=date(2026, 1, 1), amount=opening)
    for amount in payments:
        make_payment(unit, amount, date(2026, 1, 20))
    for amount, cancelled_on in expenses:
        expense = make_expense(ct.fund, amount, date(2026, 1, 15))
        if cancelled_on:
            set_now(datetime(cancelled_on.year, cancelled_on.month, cancelled_on.day, 10))
            cancel_expense(expense, user=None, reason="грешка")
    result = fund_balances(building, as_of)
    assert [row.balance for row in result.rows] == [balance]
    assert result.advances == D(advances)
    assert result.total == balance + D(advances)


def test_fund_balances_identity(world):
    payments = [(date(2026, 1, 25), D("120.00")), (date(2026, 2, 12), D("100.00"))]
    spent = [(date(2026, 1, 15), D("40.00")), (date(2026, 2, 5), D("10.00"))]
    for day in (date(2025, 12, 31), date(2026, 1, 31), date(2026, 2, 28), date(2026, 3, 31)):
        opening = D("500.00") if day >= date(2026, 1, 1) else D("0.00")
        receipts = sum((a for d, a in payments if d <= day), D("0.00"))
        expenses = sum((a for d, a in spent if d <= day), D("0.00"))
        assert fund_balances(world["building"], day).total == opening + receipts - expenses


def test_monthly_report_hand_sums(world):
    jan, feb = _report(world, 1), _report(world, 2)
    f1, f2 = world["f1"].pk, world["f2"].pk
    row = _by_fund(jan)[f1]
    assert (row.opening, row.initial, row.collected, row.expenses, row.closing) == (
        D("0.00"),
        D("500.00"),
        D("100.00"),
        D("40.00"),
        D("560.00"),
    )
    assert [(c.category, c.amount) for c in row.categories] == [(world["category"], D("40.00"))]
    row = _by_fund(jan)[f2]
    assert (row.collected, row.closing) == (D("20.00"), D("20.00"))
    assert (jan.receipts, jan.charged, jan.paid_for_period) == (
        D("120.00"),
        D("250.00"),  # u1 150.00 + u2 100.00
        D("120.00"),
    )
    assert (jan.grand_opening, jan.grand_closing) == (D("0.00"), D("580.00"))
    row = _by_fund(feb)[f1]
    assert (row.opening, row.collected, row.expenses, row.closing) == (
        D("560.00"),
        D("70.00"),
        D("0.00"),
        D("630.00"),
    )
    row = _by_fund(feb)[f2]
    assert (row.opening, row.collected, row.expenses, row.closing) == (
        D("20.00"),
        D("30.00"),
        D("10.00"),
        D("40.00"),
    )
    assert (feb.receipts, feb.paid_for_period, feb.grand_closing) == (
        D("100.00"),
        D("70.00"),
        D("670.00"),
    )


def test_monthly_row_arithmetic(world):
    for month in (1, 2, 3):
        report = _report(world, month)
        as_of = fund_balances(world["building"], report.last)
        balances = {r.fund.pk: r.balance for r in as_of.rows}
        for row in report.rows:
            assert row.closing == row.opening + row.initial + row.collected - row.expenses
            assert row.closing == balances[row.fund.pk]
            assert sum((c.amount for c in row.categories), D("0.00")) == row.expenses


def test_monthly_report_rollforward(world):
    reports = [_report(world, month) for month in (1, 2, 3)]
    for before, after in zip(reports, reports[1:], strict=False):
        assert before.grand_closing == after.grand_opening
        assert before.advances_closing == after.advances_opening
        for old, new in zip(before.rows, after.rows, strict=True):
            assert old.closing == new.opening


def test_monthly_report_global_invariant(world):
    for month in (1, 2, 3):
        report = _report(world, month)
        assert report.grand_closing - report.grand_opening == (
            report.totals.initial + report.receipts - report.totals.expenses
        )


@pytest.fixture
def advance_world(building, make_unit, make_charge, make_charge_type, make_payment):
    """Feb charge 100.00; a payment of 150.00 on 02-20 leaves a 50.00 advance at the end of Feb."""
    unit = make_unit()
    ct = make_charge_type()
    make_charge(unit, (2026, 2), ct, D("100.00"), date(2026, 2, 10))
    make_payment(unit, D("150.00"), date(2026, 2, 20))
    return {"building": building, "unit": unit, "ct": ct}


def test_monthly_report_advances_at_month_end(advance_world, make_charge):
    world = advance_world
    make_charge(world["unit"], (2026, 3), world["ct"], D("100.00"), date(2026, 3, 10))
    allocate_unit(world["unit"])  # March generation spends the advance
    assert PaymentAllocation.objects.count() == 2
    feb = monthly_report(world["building"], 2026, 2, TODAY)
    mar = monthly_report(world["building"], 2026, 3, TODAY)
    assert feb.advances_closing == D("50.00")
    assert (mar.advances_opening, mar.advances_closing) == (D("50.00"), D("0.00"))
    assert mar.rows[0].collected == D("50.00")


def test_report_collected_by_fund_jan(
    building, make_unit, make_charge, make_charge_type, make_payment
):
    unit = make_unit()
    t1, t2 = make_charge_type(), make_charge_type()
    make_charge(unit, (2026, 1), t1, D("100.00"), date(2026, 1, 10))
    make_charge(unit, (2026, 1), t2, D("50.00"), date(2026, 1, 20))
    make_payment(unit, D("120.00"), date(2026, 1, 25))  # t1 100, t2 20
    report = monthly_report(building, 2026, 1, TODAY)
    assert {row.fund.pk: row.collected for row in report.rows} == {
        t1.fund.pk: D("100.00"),
        t2.fund.pk: D("20.00"),
    }
    assert (report.advances_closing, report.receipts) == (D("0.00"), D("120.00"))


def test_report_advance_separate_feb(
    building, make_unit, make_charge, make_charge_type, make_payment
):
    unit = make_unit()
    t1, t2 = make_charge_type(), make_charge_type()
    make_charge(unit, (2026, 1), t1, D("100.00"), date(2026, 1, 10))
    make_charge(unit, (2026, 1), t2, D("50.00"), date(2026, 1, 20))
    make_payment(unit, D("120.00"), date(2026, 1, 25))
    make_payment(unit, D("60.00"), date(2026, 2, 10))  # t2 30, advance 30
    report = monthly_report(building, 2026, 2, TODAY)
    rows = {row.fund.pk: row for row in report.rows}
    assert rows[t1.fund.pk].collected == D("0.00")
    assert rows[t2.fund.pk].collected == D("30.00")
    assert (report.receipts, report.advances_closing) == (D("60.00"), D("30.00"))
    total = fund_balances(building, date(2026, 2, 28))
    assert sum((r.collected for r in total.rows), D("0.00")) + total.advances == D("180.00")


def test_past_month_frozen_after_new_payment(world, make_payment):
    before = _report(world, 2)
    make_payment(world["u1"], D("20.00"), date(2026, 3, 5))
    assert _report(world, 2) == before


def test_past_month_frozen_after_payment_cancel_today(world, set_now):
    before = [_report(world, 1), _report(world, 2)]
    set_now(datetime(2026, 3, 10, 10, 0))
    cancel_payment(world["payments"][0], user=None, reason="грешка")
    assert [_report(world, 1), _report(world, 2)] == before


def test_past_month_frozen_after_expense_cancel_today(world, set_now):
    before = [_report(world, 1), _report(world, 2)]
    set_now(datetime(2026, 3, 10, 10, 0))
    cancel_expense(world["expenses"][0], user=None, reason="грешка")
    assert [_report(world, 1), _report(world, 2)] == before


def test_past_month_frozen_after_next_month_generation(advance_world, make_charge):
    world = advance_world
    before = monthly_report(world["building"], 2026, 2, TODAY)
    make_charge(world["unit"], (2026, 3), world["ct"], D("100.00"), date(2026, 3, 10))
    allocate_unit(world["unit"])
    assert monthly_report(world["building"], 2026, 2, TODAY) == before


def test_cancel_shows_in_month_of_cancellation(
    building, make_unit, make_charge, make_charge_type, make_payment, set_now
):
    unit = make_unit()
    make_charge(unit, (2026, 1), make_charge_type(), D("100.00"), date(2026, 1, 10))
    payment = make_payment(unit, D("100.00"), date(2026, 1, 20))
    jan = monthly_report(building, 2026, 1, TODAY)
    set_now(datetime(2026, 2, 15, 10, 0))
    cancel_payment(payment, user=None, reason="грешка")
    assert monthly_report(building, 2026, 1, TODAY) == jan
    feb = monthly_report(building, 2026, 2, TODAY)
    assert feb.receipts == D("-100.00")
    assert feb.rows[0].collected == D("-100.00")
    book = cash_book(building, date(2026, 2, 1), date(2026, 2, 28))
    assert [(line.date, line.kind, line.income) for line in book.lines] == [
        (date(2026, 2, 15), "payment_cancel", D("-100.00"))
    ]
    assert (book.opening, book.closing) == (D("100.00"), D("0.00"))


def test_replay_matches_stored_allocations(world):
    stored: dict[int, Decimal] = {}
    allocations = PaymentAllocation.objects.filter(
        allocated_on__lte=TODAY, payment__is_cancelled=False
    ).select_related("charge__charge_type")
    for allocation in allocations:
        fund_id = allocation.charge.charge_type.fund_id
        stored[fund_id] = stored.get(fund_id, D("0.00")) + allocation.amount
    replay = _replay(world["building"], TODAY)
    assert replay.by_fund == stored
    assert replay.by_fund[world["f1"].pk] == D("170.00")


def test_debtor_units_match_t4_debtors(world):
    report = _report(world, 2)
    rows, _ = debtors(world["building"], date(2026, 2, 28))
    assert report.debtor_units == [(row.balance.unit, row.balance.overdue) for row in rows]
    assert [amount for _, amount in report.debtor_units] == [D("200.00"), D("80.00")]
    current = monthly_report(world["building"], 2026, 3, date(2026, 3, 15))
    assert current.debtors_as_of == date(2026, 3, 15)


@pytest.fixture
def cash_world(
    building,
    make_unit,
    make_charge,
    make_charge_type,
    make_payment,
    make_expense,
    set_now,
):
    """Jan: opening F 50; P1 100 and E1 30 on 01-10; P2 20 on 01-20 (cancelled 01-25);
    E2 10 on 01-25 (cancelled 01-28)."""
    unit = make_unit()
    ct = make_charge_type()
    make_charge(unit, (2026, 1), ct, D("100.00"), date(2026, 1, 10))
    FundOpeningBalance.objects.create(fund=ct.fund, as_of=date(2026, 1, 1), amount=D("50.00"))
    p1 = make_payment(unit, D("100.00"), date(2026, 1, 10), reference="REF1")
    make_expense(ct.fund, D("30.00"), date(2026, 1, 10))
    p2 = make_payment(unit, D("20.00"), date(2026, 1, 20))
    e2 = make_expense(ct.fund, D("10.00"), date(2026, 1, 25))
    set_now(datetime(2026, 1, 25, 10, 0))
    cancel_payment(p2, user=None, reason="грешка")
    set_now(datetime(2026, 1, 28, 10, 0))
    cancel_expense(e2, user=None, reason="грешка")
    return {"building": building, "fund": ct.fund, "p1": p1}


def test_cash_book_chronology_and_running(cash_world):
    book = cash_book(cash_world["building"], date(2026, 1, 1), date(2026, 1, 31))
    assert [(x.date.day, x.kind, x.income, x.expense, x.running) for x in book.lines] == [
        (1, "opening_balance", D("50.00"), D("0.00"), D("50.00")),
        (10, "payment", D("100.00"), D("0.00"), D("150.00")),
        (10, "expense", D("0.00"), D("30.00"), D("120.00")),
        (20, "payment", D("20.00"), D("0.00"), D("140.00")),
        (25, "expense", D("0.00"), D("10.00"), D("130.00")),
        (25, "payment_cancel", D("-20.00"), D("0.00"), D("110.00")),
        (28, "expense_cancel", D("0.00"), D("-10.00"), D("120.00")),
    ]
    assert (book.opening, book.closing) == (D("0.00"), D("120.00"))
    assert (book.income_total, book.expense_total) == (D("150.00"), D("30.00"))
    payment = book.lines[1]
    assert payment.document == "REF1"
    assert payment.funds_text == f"{cash_world['fund'].name} 100,00"
    assert book.lines[3].funds_text == "анулирано"


@pytest.mark.parametrize(
    ("date_from", "date_to"),
    [
        (date(2026, 1, 1), date(2026, 1, 31)),
        (date(2026, 1, 15), date(2026, 1, 31)),
        (date(2026, 1, 26), date(2026, 2, 28)),
    ],
)
def test_cash_book_matches_balances(cash_world, date_from, date_to):
    building = cash_world["building"]
    book = cash_book(building, date_from, date_to)
    assert book.opening == fund_balances(building, date_from - timedelta(days=1)).total
    assert book.closing == fund_balances(building, date_to).total


def _money_values(value):
    if isinstance(value, Decimal):
        yield value
    elif isinstance(value, list | tuple):
        for item in value:
            yield from _money_values(item)
    elif is_dataclass(value) and not isinstance(value, type):
        for field in fields(value):
            yield from _money_values(getattr(value, field.name))


def test_report_values_two_places(world, cash_world):
    building = world["building"]
    values = list(_money_values(monthly_report(building, 2026, 2, TODAY)))
    values += _money_values(fund_balances(building, date(2026, 2, 28)))
    values += _money_values(cash_book(building, date(2026, 1, 1), date(2026, 2, 28)))
    assert values
    assert all(value.as_tuple().exponent == -2 for value in values)
