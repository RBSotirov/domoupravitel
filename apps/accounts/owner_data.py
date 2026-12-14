"""Read-only adapters over balances and reports for the owner pages.

They copy only what an owner may see: no names of other people, no free text typed by staff and
no debtor list.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from django.db.models import QuerySet
from django.template.defaultfilters import floatformat

from apps.expenses.reports import MonthlyFundRow, monthly_report
from apps.payments import balances
from apps.payments.models import Payment, PaymentMethod
from apps.registry.models import Building, Unit

ZERO = Decimal("0.00")


@dataclass(frozen=True)
class OwnerLine:
    date: date
    kind: str
    text: str
    debit: Decimal
    credit: Decimal
    running: Decimal
    allocations: list[tuple[str, Decimal]]


@dataclass(frozen=True)
class OwnerStatement:
    unit: Unit
    building: Building
    as_of: date
    generated_on: date
    lines: list[OwnerLine]
    balance: balances.UnitBalance
    final_saldo: Decimal


@dataclass(frozen=True)
class OwnerReceipt:
    receipt_number: str
    paid_on: date
    amount: Decimal
    is_cancelled: bool
    allocations: list[tuple[str, str, Decimal]]
    advance: Decimal


@dataclass(frozen=True)
class OwnerReport:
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


def unit_summary(unit: Unit, today: date) -> balances.UnitBalance:
    return balances.unit_balance(unit, today)


def _cancelled_text(payment: Payment) -> str:
    text = f"Анулирано плащане – {payment.get_method_display()}"
    if payment.receipt_number:
        text += f", разписка {payment.receipt_number}"
    return f"{text}, {floatformat(payment.amount, 2)} €"


def owner_statement(unit: Unit, today: date) -> OwnerStatement:
    statement = balances.unit_statement(unit, today, today)
    # A statement line carries no payment id: the k-th cancelled line is the k-th cancelled
    # payment in the same (paid_on, pk) order the statement sorts by.
    cancelled = list(
        Payment.objects.filter(unit=unit, paid_on__lte=today, is_cancelled=True).order_by(
            "paid_on", "pk"
        )
    )
    line_count = sum(1 for line in statement.lines if line.kind == "cancelled")
    if line_count != len(cancelled):
        raise RuntimeError("Cancelled statement lines do not match cancelled payments.")
    pending = iter(cancelled)
    lines = []
    for line in statement.lines:
        text = _cancelled_text(next(pending)) if line.kind == "cancelled" else line.text
        lines.append(
            OwnerLine(
                line.date, line.kind, text, line.debit, line.credit, line.running, line.allocations
            )
        )
    return OwnerStatement(
        unit=unit,
        building=statement.building,
        as_of=statement.as_of,
        generated_on=statement.generated_on,
        lines=lines,
        balance=statement.balance,
        final_saldo=statement.final_saldo,
    )


def cash_receipts(unit: Unit) -> QuerySet[Payment]:
    return Payment.objects.filter(unit=unit, method=PaymentMethod.CASH).order_by("-paid_on", "-pk")


def owner_receipt(payment: Payment) -> OwnerReceipt:
    allocations = list(payment.allocations.select_related("charge__period", "charge__charge_type"))
    return OwnerReceipt(
        receipt_number=payment.receipt_number,
        paid_on=payment.paid_on,
        amount=payment.amount,
        is_cancelled=payment.is_cancelled,
        allocations=[
            (str(a.charge.period), a.charge.charge_type.name, a.amount) for a in allocations
        ],
        advance=payment.amount - sum((a.amount for a in allocations), ZERO),
    )


def owner_report(building: Building, year: int, month: int, today: date) -> OwnerReport:
    report = monthly_report(building, year, month, today)
    return OwnerReport(
        building=report.building,
        year=report.year,
        month=report.month,
        first=report.first,
        last=report.last,
        rows=report.rows,
        totals=report.totals,
        advances_opening=report.advances_opening,
        advances_closing=report.advances_closing,
        receipts=report.receipts,
        charged=report.charged,
        paid_for_period=report.paid_for_period,
        grand_opening=report.grand_opening,
        grand_closing=report.grand_closing,
    )
