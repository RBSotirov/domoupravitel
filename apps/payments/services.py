import logging
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from django.db import DatabaseError, transaction
from django.db.models import Max
from django.utils import timezone

from apps.billing.models import Charge, Period
from apps.registry.models import Building, Unit

from .models import Payment, PaymentAllocation, PaymentMethod, ReceiptSettings, allocation_date

logger = logging.getLogger(__name__)

ZERO = Decimal("0.00")

PAYMENT_ORDER = ("paid_on", "pk")
CHARGE_ORDER = ("due_date", "period__year", "period__month", "charge_type_id", "pk")


class PaymentError(Exception):
    """The message is user-facing (Bulgarian)."""


@dataclass
class AllocationResult:
    unit: Unit
    created: int = 0
    increased: int = 0
    removed: int = 0
    allocated: Decimal = ZERO
    advance: Decimal = ZERO


def oldest_first(
    payments: Sequence[tuple[int, Decimal]], charges: Sequence[tuple[int, Decimal]]
) -> tuple[dict[tuple[int, int], Decimal], Decimal]:
    """Greedy oldest-first cover of ordered (pk, amount) charges by ordered payments.

    Returns the ``(payment_pk, charge_pk) -> amount`` target and the leftover advance.
    """
    left = [amount for _, amount in payments]
    open_amounts = [amount for _, amount in charges]
    target: dict[tuple[int, int], Decimal] = {}
    i = j = 0
    while i < len(payments) and j < len(charges):
        part = min(left[i], open_amounts[j])
        target[(payments[i][0], charges[j][0])] = part
        left[i] -= part
        open_amounts[j] -= part
        if left[i] == 0:
            i += 1
        if open_amounts[j] == 0:
            j += 1
    return target, sum(left, ZERO)


def check_period_open(paid_on: date, *, lock: bool) -> None:
    """Refuse a payment dated in a closed period.

    ``lock=True`` locks the (possibly just created) period row, like ``generate_charges``, so a
    concurrent close waits for the payment. ``lock=False`` is only a form-level read.
    """
    if lock:
        period, _ = Period.objects.get_or_create(year=paid_on.year, month=paid_on.month)
        period = Period.objects.select_for_update().get(pk=period.pk)
    else:
        period = Period.objects.filter(year=paid_on.year, month=paid_on.month).first()
    if period is not None and period.is_closed:
        raise PaymentError(f"Периодът {period} е затворен — плащания с дата в него не се приемат.")


def next_receipt_number(building: Building, year: int) -> tuple[int, str]:
    """Next (seq, number) for the building and year. Call only under a locked building."""
    settings = ReceiptSettings.objects.filter(building=building).first()
    prefix = settings.prefix if settings else ""
    base = settings.start_number - 1 if settings and settings.start_year == year else 0
    last = Payment.objects.filter(building=building, receipt_year=year).aggregate(
        last=Max("receipt_seq")
    )["last"]
    seq = max(base, last or 0) + 1
    return seq, f"{prefix}{year}-{seq:04d}"


def record_payment(payment: Payment, *, user) -> Payment:
    try:
        with transaction.atomic():
            unit = Unit.objects.select_related("entrance__building").get(pk=payment.unit_id)
            if payment.building_id is None:
                payment.building = unit.entrance.building
            elif payment.building_id != unit.entrance.building_id:
                raise PaymentError("Обектът е от друга сграда.")
            building = Building.objects.select_for_update().get(pk=payment.building_id)
            check_period_open(payment.paid_on, lock=True)
            if payment.amount is None or payment.amount <= 0:
                raise PaymentError("Сумата трябва да е по-голяма от 0.")
            if payment.paid_on > timezone.localdate():
                raise PaymentError("Датата на плащане не може да е в бъдещето.")
            if payment.method == PaymentMethod.CASH:
                payment.receipt_year = payment.paid_on.year
                payment.receipt_seq, payment.receipt_number = next_receipt_number(
                    building, payment.receipt_year
                )
            else:
                payment.receipt_year = payment.receipt_seq = None
                payment.receipt_number = ""
            payment.created_by = user
            payment.save()
            allocate_unit(unit)
    except DatabaseError as exc:
        logger.warning("record_payment failed", exc_info=exc)
        raise PaymentError("Плащането не е записано. Опитайте отново.") from exc
    return payment


def cancel_payment(payment: Payment, *, user, reason: str) -> Payment:
    reason = (reason or "").strip()
    if not reason:
        raise PaymentError("Посочете причина за анулирането.")
    if len(reason) > Payment._meta.get_field("cancel_reason").max_length:
        raise PaymentError("Причината за анулиране е твърде дълга.")
    try:
        with transaction.atomic():
            check_period_open(payment.paid_on, lock=True)
            unit = Unit.objects.select_for_update().get(pk=payment.unit_id)
            locked = Payment.objects.select_for_update().get(pk=payment.pk)
            if locked.is_cancelled:
                raise PaymentError("Плащането вече е анулирано.")
            locked.allocations.all().delete()
            locked.is_cancelled = True
            locked.cancelled_at = timezone.now()
            locked.cancelled_by = user
            locked.cancel_reason = reason
            locked.save(
                update_fields=["is_cancelled", "cancelled_at", "cancelled_by", "cancel_reason"]
            )
            allocate_unit(unit)
    except DatabaseError as exc:
        logger.warning("cancel_payment failed", exc_info=exc)
        raise PaymentError("Плащането не е анулирано. Опитайте отново.") from exc
    payment.refresh_from_db()
    return payment


def allocate_unit(unit: Unit) -> AllocationResult:
    """Cover the unit's charges with its payments, oldest charge first, from scratch.

    The target allocation is recomputed over all non-cancelled payments and all charges, then
    diffed against the stored rows, so a cancel or a late older charge moves money to the oldest
    open charge. Nothing is written when the stored rows already match.
    """
    result = AllocationResult(unit=unit)
    with transaction.atomic():
        Unit.objects.select_for_update().get(pk=unit.pk)
        payment_rows = list(
            Payment.objects.filter(unit=unit, is_cancelled=False).order_by(*PAYMENT_ORDER)
        )
        # TODO: приоритет на фонд при частично плащане — изисква решение на ОС.
        charges = Charge.objects.filter(unit=unit).select_related("period")
        charge_rows = [c for c in charges.order_by(*CHARGE_ORDER) if c.amount > 0]
        target, result.advance = oldest_first(
            [(p.pk, p.amount) for p in payment_rows], [(c.pk, c.amount) for c in charge_rows]
        )
        paid_on = {p.pk: p.paid_on for p in payment_rows}
        periods = {c.pk: c.period for c in charge_rows}
        stored = {
            (a.payment_id, a.charge_id): a
            for a in PaymentAllocation.objects.filter(payment__unit=unit)
        }
        stale = [a.pk for key, a in stored.items() if key not in target]
        if stale:
            PaymentAllocation.objects.filter(pk__in=stale).delete()
            result.removed = len(stale)
        for (payment_id, charge_id), amount in target.items():
            row = stored.get((payment_id, charge_id))
            if row is None:
                period = periods[charge_id]
                PaymentAllocation.objects.create(
                    payment_id=payment_id,
                    charge_id=charge_id,
                    amount=amount,
                    allocated_on=allocation_date(paid_on[payment_id], period.year, period.month),
                )
                result.created += 1
                result.allocated += amount
            elif row.amount != amount:
                PaymentAllocation.objects.filter(pk=row.pk).update(amount=amount)
                result.increased += 1
                result.allocated += max(amount - row.amount, ZERO)
    return result


def allocate_units(unit_ids: Iterable[int]) -> list[AllocationResult]:
    results = []
    for unit in Unit.objects.filter(pk__in=set(unit_ids)).order_by("pk"):
        results.append(allocate_unit(unit))
    return results


def allocate_building(building: Building) -> list[AllocationResult]:
    ids = Unit.objects.filter(entrance__building=building).values_list("pk", flat=True)
    return allocate_units(ids)

