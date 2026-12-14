import logging
from dataclasses import dataclass, field
from datetime import date

from django.db import DatabaseError, transaction
from django.utils import timezone

from apps.billing.models import Fund, Period
from apps.registry.models import Building

from .models import Expense, FundOpeningBalance
from .reports import fund_balances

logger = logging.getLogger(__name__)

EXPENSE_CLOSED = "разходи с дата в него не се приемат"
OPENING_CLOSED = "началното салдо не може да се променя"


class ExpenseError(Exception):
    """The message is user-facing (Bulgarian)."""


@dataclass
class ExpenseResult:
    expense: Expense
    warnings: list[str] = field(default_factory=list)


def _lock_period(on: date) -> Period:
    period, _ = Period.objects.get_or_create(year=on.year, month=on.month)
    return Period.objects.select_for_update().get(pk=period.pk)


def check_period_open(on: date, *, lock: bool, what: str = EXPENSE_CLOSED) -> None:
    """Refuse a date in a closed period; ``lock=True`` locks the period row like payments do."""
    if lock:
        period = _lock_period(on)
    else:
        period = Period.objects.filter(year=on.year, month=on.month).first()
    if period is not None and period.is_closed:
        raise ExpenseError(f"Периодът {period} е затворен — {what}.")


def record_expense(expense: Expense, *, user) -> ExpenseResult:
    warnings: list[str] = []
    try:
        with transaction.atomic():
            Building.objects.select_for_update().get(pk=expense.building_id)
            check_period_open(expense.spent_on, lock=True)
            fund = Fund.objects.select_for_update().get(pk=expense.fund_id)
            if fund.building_id != expense.building_id:
                raise ExpenseError("Фондът е на друга сграда.")
            if expense.amount is None or expense.amount <= 0:
                raise ExpenseError("Сумата трябва да е по-голяма от 0.")
            today = timezone.localdate()
            if expense.spent_on > today:
                raise ExpenseError("Датата на разхода не може да е в бъдещето.")
            expense.created_by = user
            expense.save()
            as_of = max(expense.spent_on, today)
            balances = fund_balances(expense.building, as_of)
            row = next(r for r in balances.rows if r.fund.pk == fund.pk)
            if row.balance < 0:
                warnings.append(
                    f"Внимание: фонд „{fund}“ остава с отрицателно салдо "
                    f"{row.balance} € към {as_of:%d.%m.%Y}."
                )
    except DatabaseError as exc:
        logger.warning("record_expense failed", exc_info=exc)
        raise ExpenseError("Разходът не е записан. Опитайте отново.") from exc
    return ExpenseResult(expense=expense, warnings=warnings)


def cancel_expense(expense: Expense, *, user, reason: str) -> Expense:
    reason = (reason or "").strip()
    if not reason:
        raise ExpenseError("Посочете причина за анулирането.")
    if len(reason) > Expense._meta.get_field("cancel_reason").max_length:
        raise ExpenseError("Причината за анулиране е твърде дълга.")
    try:
        with transaction.atomic():
            check_period_open(expense.spent_on, lock=True)
            locked = Expense.objects.select_for_update().get(pk=expense.pk)
            if locked.is_cancelled:
                raise ExpenseError("Разходът вече е анулиран.")
            locked.is_cancelled = True
            locked.cancelled_at = timezone.now()
            locked.cancelled_by = user
            locked.cancel_reason = reason
            locked.save(
                update_fields=["is_cancelled", "cancelled_at", "cancelled_by", "cancel_reason"]
            )
    except DatabaseError as exc:
        logger.warning("cancel_expense failed", exc_info=exc)
        raise ExpenseError("Разходът не е анулиран. Опитайте отново.") from exc
    expense.refresh_from_db()
    return expense


def save_opening_balance(obj: FundOpeningBalance, *, previous_as_of: date | None) -> None:
    """Save under the Period locks; the model ``clean()`` is only the lock-free check."""
    months = {(on.year, on.month) for on in (previous_as_of, obj.as_of) if on is not None}
    try:
        with transaction.atomic():
            for year, month in sorted(months):
                check_period_open(date(year, month, 1), lock=True, what=OPENING_CLOSED)
            obj.save()
    except DatabaseError as exc:
        logger.warning("save_opening_balance failed", exc_info=exc)
        raise ExpenseError("Началното салдо не е записано. Опитайте отново.") from exc
