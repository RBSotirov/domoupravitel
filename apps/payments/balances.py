"""Read-only balances. Every sum is a Decimal; nothing here writes.

"As of a date" means: payments with ``paid_on <= date`` (cancelled ones never count) and charges of
the periods up to the month of the date.
"""

import calendar
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from django.db.models import Q, Sum

from apps.billing.models import Charge, Fund
from apps.registry.models import Building, Occupancy, Unit

from .models import Payment, PaymentAllocation

# TODO: лихва/неустойка за закъснение — не се смята, изисква решение на ОС.

ZERO = Decimal("0.00")
HUNDRED = Decimal("100")


@dataclass(frozen=True)
class UnitBalance:
    unit: Unit
    as_of: date
    charged: Decimal
    paid: Decimal
    applied: Decimal
    advance: Decimal
    due: Decimal
    overdue: Decimal
    oldest_unpaid_due: date | None

    @property
    def days_late(self) -> int | None:
        if self.overdue > 0 and self.oldest_unpaid_due is not None:
            return (self.as_of - self.oldest_unpaid_due).days
        return None


@dataclass(frozen=True)
class DebtorRow:
    balance: UnitBalance
    owners: list[str]


@dataclass(frozen=True)
class FundRow:
    fund: Fund
    period_amount: Decimal
    total_amount: Decimal


@dataclass(frozen=True)
class FundReport:
    rows: list[FundRow]
    unallocated_period: Decimal
    unallocated_total: Decimal
    paid_period: Decimal
    paid_total: Decimal


@dataclass(frozen=True)
class Dashboard:
    building: Building
    period_label: str
    as_of: date
    charged: Decimal
    collected: Decimal
    rate_pct: Decimal | None
    debtors_count: int
    overdue_total: Decimal
    funds: FundReport


@dataclass(frozen=True)
class StatementLine:
    date: date
    kind: str  # "charge" | "payment" | "cancelled"
    text: str
    debit: Decimal
    credit: Decimal
    running: Decimal
    allocations: list[tuple[str, Decimal]]


@dataclass(frozen=True)
class Statement:
    building: Building
    unit: Unit
    owners: list[str]
    as_of: date
    generated_on: date
    lines: list[StatementLine]
    balance: UnitBalance
    final_saldo: Decimal


def _sum(queryset) -> Decimal:
    return queryset.aggregate(total=Sum("amount"))["total"] or ZERO


def _counted_periods(as_of: date, prefix: str = "") -> Q:
    return Q(**{f"{prefix}period__year__lt": as_of.year}) | Q(
        **{f"{prefix}period__year": as_of.year, f"{prefix}period__month__lte": as_of.month}
    )


def _balances(units: list[Unit], unit_filter: dict, as_of: date) -> list[UnitBalance]:
    """One fixed set of queries for the given units; ``unit_filter`` is on ``unit__...``."""
    charges = Charge.objects.filter(_counted_periods(as_of), **unit_filter).values_list(
        "pk", "unit_id", "amount", "due_date"
    )
    payments = Payment.objects.filter(is_cancelled=False, paid_on__lte=as_of, **unit_filter)
    allocations = PaymentAllocation.objects.filter(
        _counted_periods(as_of, "charge__"),
        payment__is_cancelled=False,
        payment__paid_on__lte=as_of,
        **{f"payment__{key}": value for key, value in unit_filter.items()},
    ).values_list("charge_id", "amount")
    applied_to: dict[int, Decimal] = {}
    for charge_id, amount in allocations:
        applied_to[charge_id] = applied_to.get(charge_id, ZERO) + amount
    paid_by_unit = {
        row["unit_id"]: row["total"]
        for row in payments.values("unit_id").annotate(total=Sum("amount"))
    }
    per_unit: dict[int, list] = {}
    for pk, unit_id, amount, due_date in charges:
        per_unit.setdefault(unit_id, []).append((pk, amount, due_date))
    balances = []
    for unit in units:
        charged = applied = overdue = ZERO
        oldest = None
        for pk, amount, due_date in per_unit.get(unit.pk, []):
            covered = applied_to.get(pk, ZERO)
            charged += amount
            applied += covered
            if amount - covered > 0:
                if oldest is None or due_date < oldest:
                    oldest = due_date
                if due_date < as_of:
                    overdue += amount - covered
        paid = paid_by_unit.get(unit.pk, ZERO)
        balances.append(
            UnitBalance(
                unit=unit,
                as_of=as_of,
                charged=charged,
                paid=paid,
                applied=applied,
                advance=paid - applied,
                due=charged - applied,
                overdue=overdue,
                oldest_unpaid_due=oldest,
            )
        )
    return balances


def unit_balance(unit: Unit, as_of: date) -> UnitBalance:
    return _balances([unit], {"unit_id": unit.pk}, as_of)[0]


def building_balances(building: Building, as_of: date) -> list[UnitBalance]:
    units = list(Unit.objects.filter(entrance__building=building).select_related("entrance"))
    return _balances(units, {"unit__entrance__building": building}, as_of)


def _owner_names(unit_filter: dict, as_of: date) -> dict[int, list[str]]:
    rows = (
        Occupancy.objects.owners()
        .active_on(as_of)
        .filter(**unit_filter)
        .select_related("person")
        .order_by("person__full_name", "pk")
    )
    names: dict[int, list[str]] = {}
    for occupancy in rows:
        names.setdefault(occupancy.unit_id, []).append(occupancy.person.full_name)
    return names


def debtors(building: Building, as_of: date) -> tuple[list[DebtorRow], Decimal]:
    owners = _owner_names({"unit__entrance__building": building}, as_of)
    indexed = [
        (index, balance)
        for index, balance in enumerate(building_balances(building, as_of))
        if balance.overdue > 0
    ]
    indexed.sort(key=lambda item: (-item[1].overdue, item[0]))
    rows = [DebtorRow(balance, owners.get(balance.unit.pk, [])) for _, balance in indexed]
    return rows, sum((row.balance.overdue for row in rows), ZERO)


def fund_collections(building: Building, date_from: date, date_to: date) -> FundReport:
    allocations = PaymentAllocation.objects.filter(
        payment__building=building, payment__is_cancelled=False, payment__paid_on__lte=date_to
    )

    def by_fund(queryset) -> dict[int, Decimal]:
        grouped = queryset.values("charge__charge_type__fund_id").annotate(total=Sum("amount"))
        return {row["charge__charge_type__fund_id"]: row["total"] for row in grouped}

    total = by_fund(allocations)
    period = by_fund(allocations.filter(payment__paid_on__gte=date_from))
    payments = Payment.objects.filter(building=building, is_cancelled=False, paid_on__lte=date_to)
    paid_total = _sum(payments)
    paid_period = _sum(payments.filter(paid_on__gte=date_from))
    rows = [
        FundRow(fund, period.get(fund.pk, ZERO), total.get(fund.pk, ZERO))
        for fund in Fund.objects.filter(building=building)
    ]
    return FundReport(
        rows=rows,
        unallocated_period=paid_period - sum(period.values(), ZERO),
        unallocated_total=paid_total - sum(total.values(), ZERO),
        paid_period=paid_period,
        paid_total=paid_total,
    )


def dashboard(building: Building, year: int, month: int, today: date) -> Dashboard:
    first = date(year, month, 1)
    last = date(year, month, calendar.monthrange(year, month)[1])
    as_of = min(today, last)
    charged = _sum(
        Charge.objects.filter(
            period__year=year, period__month=month, charge_type__building=building
        )
    )
    collected = _sum(
        Payment.objects.filter(
            building=building, is_cancelled=False, paid_on__gte=first, paid_on__lte=last
        )
    )
    rate = (collected / charged * HUNDRED).quantize(Decimal("0.1")) if charged else None
    rows, overdue_total = debtors(building, as_of)
    return Dashboard(
        building=building,
        period_label=f"{month:02d}.{year}",
        as_of=as_of,
        charged=charged,
        collected=collected,
        rate_pct=rate,
        debtors_count=len(rows),
        overdue_total=overdue_total,
        funds=fund_collections(building, first, last),
    )


def unit_statement(unit: Unit, as_of: date, generated_on: date) -> Statement:
    building = unit.entrance.building
    balance = unit_balance(unit, as_of)
    charges = (
        Charge.objects.filter(_counted_periods(as_of), unit=unit)
        .select_related("period", "charge_type__fund")
        .order_by("due_date", "period__year", "period__month", "charge_type_id", "pk")
    )
    payments = list(Payment.objects.filter(unit=unit, paid_on__lte=as_of).order_by("paid_on", "pk"))
    allocation_rows = (
        PaymentAllocation.objects.filter(payment__in=payments)
        .select_related("charge__period", "charge__charge_type")
        .order_by("charge__due_date", "pk")
    )
    covered: dict[int, list[tuple[str, Decimal]]] = {}
    for allocation in allocation_rows:
        charge = allocation.charge
        text = f"{charge.period} – {charge.charge_type.name}"
        covered.setdefault(allocation.payment_id, []).append((text, allocation.amount))
    entries = []
    for charge in charges:
        text = f"{charge.period} – {charge.charge_type.name} – {charge.charge_type.fund.name}"
        entries.append((charge.due_date, 0, charge.pk, "charge", text, charge.amount, ZERO, []))
    for payment in payments:
        text = payment.get_method_display()
        if payment.receipt_number:
            text += f", разписка {payment.receipt_number}"
        if payment.is_cancelled:
            entries.append(
                (
                    payment.paid_on,
                    1,
                    payment.pk,
                    "cancelled",
                    f"{text} {payment.amount} € – анулирано: {payment.cancel_reason}",
                    ZERO,
                    ZERO,
                    [],
                )
            )
        else:
            entries.append(
                (
                    payment.paid_on,
                    1,
                    payment.pk,
                    "payment",
                    text,
                    ZERO,
                    payment.amount,
                    covered.get(payment.pk, []),
                )
            )
    entries.sort(key=lambda entry: entry[:3])
    lines = []
    running = ZERO
    for line_date, _, _, kind, text, debit, credit, allocations in entries:
        running += debit - credit
        lines.append(StatementLine(line_date, kind, text, debit, credit, running, allocations))
    owners = _owner_names({"unit": unit}, as_of).get(unit.pk, [])
    return Statement(
        building=building,
        unit=unit,
        owners=owners,
        as_of=as_of,
        generated_on=generated_on,
        lines=lines,
        balance=balance,
        final_saldo=balance.charged - balance.paid,
    )
