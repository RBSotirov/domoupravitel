"""Read-only fund, monthly and cash-book reports computed "as of a date". Nothing here writes.

The allocation of payments to charges is replayed in memory with the same oldest-first rule as
``payments.services.allocate_unit``, so a past date is not affected by later rebalancing. A payment
or an expense counts as of day D when its book date is ``<= D`` and it was not cancelled before the
end of D. Datetimes are converted with ``localtime(dt).date()``, never ``localdate(dt)``.
"""

import calendar
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.db.models import Q, Sum
from django.utils import timezone

from apps.billing.models import Charge, Fund
from apps.payments.models import Payment
from apps.payments.services import CHARGE_ORDER, PAYMENT_ORDER, oldest_first
from apps.registry.models import Building, Unit

from .models import Expense, ExpenseCategory, FundOpeningBalance

ZERO = Decimal("0.00")

RANK = {"opening_balance": 0, "payment": 1, "expense": 2, "payment_cancel": 3, "expense_cancel": 4}


def _cutoff(day: date) -> datetime:
    return timezone.make_aware(datetime.combine(day + timedelta(days=1), time.min))


def _local_day(moment: datetime) -> date:
    return timezone.localtime(moment).date()


def _counted(queryset, date_field: str, as_of: date):
    """Rows dated ``<= as_of`` that were not cancelled before the end of ``as_of``."""
    return queryset.filter(**{f"{date_field}__lte": as_of}).filter(
        Q(is_cancelled=False) | Q(cancelled_at__gte=_cutoff(as_of))
    )


def _month_bounds(year: int, month: int) -> tuple[date, date]:
    return date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])


def money_text(value: Decimal) -> str:
    return str(value).replace(".", ",")


@dataclass(frozen=True)
class Replay:
    applied: dict[int, Decimal]
    by_fund: dict[int, Decimal]
    advances: Decimal
    per_payment: dict[int, list[tuple[int, Decimal]]]
    charge_rows: dict[int, tuple[int, int, int, int, Decimal, date]]


def _replay(building: Building, as_of: date) -> Replay:
    payments = (
        _counted(Payment.objects.filter(building=building), "paid_on", as_of)
        .order_by(*PAYMENT_ORDER)
        .values_list("pk", "unit_id", "amount")
    )
    counted_periods = Q(period__year__lt=as_of.year) | Q(
        period__year=as_of.year, period__month__lte=as_of.month
    )
    charges = (
        Charge.objects.filter(counted_periods, unit__entrance__building=building, amount__gt=0)
        .order_by(*CHARGE_ORDER)
        .values_list(
            "pk",
            "unit_id",
            "period__year",
            "period__month",
            "charge_type__fund_id",
            "amount",
            "due_date",
        )
    )
    payments_by_unit: dict[int, list[tuple[int, Decimal]]] = {}
    per_payment: dict[int, list[tuple[int, Decimal]]] = {}
    for pk, unit_id, amount in payments:
        payments_by_unit.setdefault(unit_id, []).append((pk, amount))
        per_payment[pk] = []
    charges_by_unit: dict[int, list[tuple[int, Decimal]]] = {}
    charge_rows: dict[int, tuple[int, int, int, int, Decimal, date]] = {}
    for pk, unit_id, year, month, fund_id, amount, due_date in charges:
        charges_by_unit.setdefault(unit_id, []).append((pk, amount))
        charge_rows[pk] = (unit_id, year, month, fund_id, amount, due_date)
    applied: dict[int, Decimal] = {}
    by_fund: dict[int, Decimal] = {}
    advances = ZERO
    for unit_id, unit_payments in payments_by_unit.items():
        target, leftover = oldest_first(unit_payments, charges_by_unit.get(unit_id, []))
        advances += leftover
        for (payment_id, charge_id), amount in target.items():
            fund_id = charge_rows[charge_id][3]
            applied[charge_id] = applied.get(charge_id, ZERO) + amount
            by_fund[fund_id] = by_fund.get(fund_id, ZERO) + amount
            per_payment[payment_id].append((fund_id, amount))
    return Replay(applied, by_fund, advances, per_payment, charge_rows)


def _cum_expenses(building: Building, as_of: date) -> dict[tuple[int, int], Decimal]:
    rows = (
        _counted(Expense.objects.filter(building=building), "spent_on", as_of)
        .order_by()
        .values("fund_id", "category_id")
        .annotate(total=Sum("amount"))
    )
    return {(row["fund_id"], row["category_id"]): row["total"] for row in rows}


def _cum_receipts(building: Building, as_of: date) -> Decimal:
    total = (
        _counted(Payment.objects.filter(building=building), "paid_on", as_of)
        .order_by()
        .aggregate(total=Sum("amount"))["total"]
    )
    return ZERO + (total or ZERO)


def _openings(building: Building, as_of: date) -> dict[int, Decimal]:
    rows = FundOpeningBalance.objects.filter(fund__building=building, as_of__lte=as_of)
    return {row.fund_id: row.amount for row in rows}


@dataclass(frozen=True)
class FundBalance:
    fund: Fund
    opening: Decimal
    collected: Decimal
    expenses: Decimal
    balance: Decimal


@dataclass(frozen=True)
class FundBalances:
    building: Building
    as_of: date
    rows: list[FundBalance]
    advances: Decimal
    total: Decimal


@dataclass(frozen=True)
class _Snapshot:
    replay: Replay
    expenses: dict[tuple[int, int], Decimal]
    receipts: Decimal
    openings: dict[int, Decimal]
    balances: FundBalances


def _snapshot(building: Building, as_of: date) -> _Snapshot:
    replay = _replay(building, as_of)
    expenses = _cum_expenses(building, as_of)
    openings = _openings(building, as_of)
    spent: dict[int, Decimal] = {}
    for (fund_id, _), amount in expenses.items():
        spent[fund_id] = spent.get(fund_id, ZERO) + amount
    rows = []
    for fund in Fund.objects.filter(building=building):
        opening = ZERO + openings.get(fund.pk, ZERO)
        collected = ZERO + replay.by_fund.get(fund.pk, ZERO)
        expense = ZERO + spent.get(fund.pk, ZERO)
        rows.append(FundBalance(fund, opening, collected, expense, opening + collected - expense))
    total = sum((row.balance for row in rows), ZERO) + replay.advances
    balances = FundBalances(building, as_of, rows, replay.advances, total)
    return _Snapshot(replay, expenses, _cum_receipts(building, as_of), openings, balances)


def fund_balances(building: Building, as_of: date) -> FundBalances:
    return _snapshot(building, as_of).balances


@dataclass(frozen=True)
class CategoryAmount:
    category: ExpenseCategory
    amount: Decimal


@dataclass(frozen=True)
class MonthlyFundRow:
    fund: Fund | None
    opening: Decimal
    initial: Decimal
    collected: Decimal
    expenses: Decimal
    categories: list[CategoryAmount]
    closing: Decimal


@dataclass(frozen=True)
class MonthlyReport:
    building: Building
    year: int
    month: int
    first: date
    last: date
    rows: list[MonthlyFundRow]
    totals: MonthlyFundRow
    advances_opening: Decimal
    advances_closing: Decimal
    receipts: Decimal
    charged: Decimal
    paid_for_period: Decimal
    grand_opening: Decimal
    grand_closing: Decimal
    debtors_as_of: date
    debtor_units: list[tuple[Unit, Decimal]]


def _category_rows(
    movement: dict[tuple[int, int], Decimal], categories: dict[int, ExpenseCategory], fund_id
) -> list[CategoryAmount]:
    per_category: dict[int, Decimal] = {}
    for (row_fund_id, category_id), amount in movement.items():
        if fund_id is None or row_fund_id == fund_id:
            per_category[category_id] = per_category.get(category_id, ZERO) + amount
    rows = [
        CategoryAmount(categories[category_id], amount)
        for category_id, amount in per_category.items()
        if amount != 0
    ]
    return sorted(rows, key=lambda row: row.category.name)


def _debtor_units(building: Building, as_of: date) -> list[tuple[Unit, Decimal]]:
    replay = _replay(building, as_of)
    owed: dict[int, Decimal] = {}
    for charge_id, (unit_id, _, _, _, amount, due_date) in replay.charge_rows.items():
        if due_date < as_of:
            open_amount = amount - replay.applied.get(charge_id, ZERO)
            owed[unit_id] = owed.get(unit_id, ZERO) + open_amount
    units = list(Unit.objects.filter(entrance__building=building).select_related("entrance"))
    indexed = [
        (index, unit, owed[unit.pk])
        for index, unit in enumerate(units)
        if owed.get(unit.pk, ZERO) > 0
    ]
    indexed.sort(key=lambda item: (-item[2], item[0]))
    return [(unit, amount) for _, unit, amount in indexed]


def monthly_report(
    building: Building, year: int, month: int, today: date | None = None
) -> MonthlyReport:
    today = today or timezone.localdate()
    first, last = _month_bounds(year, month)
    before, after = _snapshot(building, first - timedelta(days=1)), _snapshot(building, last)
    categories = {category.pk: category for category in ExpenseCategory.objects.all()}
    movement = {
        key: after.expenses.get(key, ZERO) - before.expenses.get(key, ZERO)
        for key in after.expenses.keys() | before.expenses.keys()
    }
    rows = []
    for old, new in zip(before.balances.rows, after.balances.rows, strict=True):
        fund_id = new.fund.pk
        initial = ZERO + after.openings.get(fund_id, ZERO) - before.openings.get(fund_id, ZERO)
        collected = new.collected - old.collected
        expenses = new.expenses - old.expenses
        rows.append(
            MonthlyFundRow(
                fund=new.fund,
                opening=old.balance,
                initial=initial,
                collected=collected,
                expenses=expenses,
                categories=_category_rows(movement, categories, fund_id),
                closing=old.balance + initial + collected - expenses,
            )
        )
    totals = MonthlyFundRow(
        fund=None,
        opening=sum((row.opening for row in rows), ZERO),
        initial=sum((row.initial for row in rows), ZERO),
        collected=sum((row.collected for row in rows), ZERO),
        expenses=sum((row.expenses for row in rows), ZERO),
        categories=_category_rows(movement, categories, None),
        closing=sum((row.closing for row in rows), ZERO),
    )
    period_charges = Charge.objects.filter(
        period__year=year, period__month=month, charge_type__building=building
    )
    charged = ZERO + (period_charges.aggregate(total=Sum("amount"))["total"] or ZERO)
    paid_for_period = sum(
        (
            after.replay.applied.get(charge_id, ZERO)
            for charge_id, row in after.replay.charge_rows.items()
            if (row[1], row[2]) == (year, month)
        ),
        ZERO,
    )
    debtors_as_of = min(last, today)
    return MonthlyReport(
        building=building,
        year=year,
        month=month,
        first=first,
        last=last,
        rows=rows,
        totals=totals,
        advances_opening=before.balances.advances,
        advances_closing=after.balances.advances,
        receipts=after.receipts - before.receipts,
        charged=charged,
        paid_for_period=paid_for_period,
        grand_opening=before.balances.total,
        grand_closing=after.balances.total,
        debtors_as_of=debtors_as_of,
        debtor_units=_debtor_units(building, debtors_as_of),
    )


@dataclass(frozen=True)
class CashBookLine:
    date: date
    kind: str
    document: str
    counterpart: str
    funds_text: str
    description: str
    income: Decimal
    expense: Decimal
    running: Decimal


@dataclass(frozen=True)
class CashBook:
    building: Building
    date_from: date
    date_to: date
    opening: Decimal
    lines: list[CashBookLine]
    closing: Decimal
    income_total: Decimal
    expense_total: Decimal


def _funds_text(payment: Payment, replay: Replay, fund_names: dict[int, str]) -> str:
    if payment.pk not in replay.per_payment:
        return "анулирано"
    parts = [
        f"{fund_names.get(fund_id, '?')} {money_text(amount)}"
        for fund_id, amount in replay.per_payment[payment.pk]
    ]
    advance = payment.amount - sum((amount for _, amount in replay.per_payment[payment.pk]), ZERO)
    if advance > 0:
        parts.append(f"аванс {money_text(advance)}")
    return "; ".join(parts)


def cash_book(building: Building, date_from: date, date_to: date) -> CashBook:
    opening = _snapshot(building, date_from - timedelta(days=1)).balances.total
    replay = _replay(building, date_to)
    fund_names = {fund.pk: fund.name for fund in Fund.objects.filter(building=building)}
    raw: list[tuple[date, int, int, dict]] = []

    def add(day: date, kind: str, pk: int, **fields) -> None:
        values = {"document": "", "counterpart": "", "funds_text": "", "description": ""}
        values.update(fields, kind=kind, date=day)
        raw.append((day, RANK[kind], pk, values))

    balances = FundOpeningBalance.objects.filter(
        fund__building=building, as_of__gte=date_from, as_of__lte=date_to
    ).select_related("fund")
    for item in balances:
        add(
            item.as_of,
            "opening_balance",
            item.pk,
            description=f"Начално салдо – {item.fund.name}",
            income=max(item.amount, ZERO),
            expense=max(-item.amount, ZERO),
        )
    payments = Payment.objects.filter(building=building).select_related("unit__entrance")
    for payment in payments.filter(paid_on__gte=date_from, paid_on__lte=date_to):
        add(
            payment.paid_on,
            "payment",
            payment.pk,
            document=payment.receipt_number or payment.reference,
            counterpart=str(payment.unit),
            funds_text=_funds_text(payment, replay, fund_names),
            description=payment.get_method_display(),
            income=payment.amount,
            expense=ZERO,
        )
    for payment in payments.filter(is_cancelled=True):
        day = max(_local_day(payment.cancelled_at), payment.paid_on)
        if date_from <= day <= date_to:
            add(
                day,
                "payment_cancel",
                payment.pk,
                document=payment.receipt_number or payment.reference,
                counterpart=str(payment.unit),
                description=f"Анулиране: {payment.cancel_reason}",
                income=-payment.amount,
                expense=ZERO,
            )
    expenses = Expense.objects.filter(building=building).select_related("fund", "category")
    for expense in expenses.filter(spent_on__gte=date_from, spent_on__lte=date_to):
        add(
            expense.spent_on,
            "expense",
            expense.pk,
            document=expense.document_number,
            counterpart=expense.supplier,
            funds_text=expense.fund.name,
            description=f"{expense.category}: {expense.description}",
            income=ZERO,
            expense=expense.amount,
        )
    for expense in expenses.filter(is_cancelled=True):
        day = max(_local_day(expense.cancelled_at), expense.spent_on)
        if date_from <= day <= date_to:
            add(
                day,
                "expense_cancel",
                expense.pk,
                document=expense.document_number,
                counterpart=expense.supplier,
                funds_text=expense.fund.name,
                description=f"Анулиране: {expense.cancel_reason}",
                income=ZERO,
                expense=-expense.amount,
            )
    raw.sort(key=lambda item: item[:3])
    lines = []
    running = opening
    for _, _, _, values in raw:
        running += values["income"] - values["expense"]
        lines.append(CashBookLine(running=running, **values))
    return CashBook(
        building=building,
        date_from=date_from,
        date_to=date_to,
        opening=opening,
        lines=lines,
        closing=running,
        income_total=sum((line.income for line in lines), ZERO),
        expense_total=sum((line.expense for line in lines), ZERO),
    )
