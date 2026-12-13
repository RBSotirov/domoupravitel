import hashlib
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal

from django.db import DatabaseError, transaction
from django.utils import timezone

from apps.registry.models import Building, Unit

from .calculator import CENT, CalculationError, calculate, monthly_equivalents
from .models import DEFAULT_FUND_NAMES, Charge, ChargeType, Frequency, Fund, Period


class BillingError(Exception):
    """The message is user-facing (Bulgarian)."""


class PeriodClosedError(BillingError):
    def __init__(self, period):
        super().__init__(f"Периодът {period} е затворен — нищо не се начислява.")


class PreviewStaleError(BillingError):
    def __init__(self):
        super().__init__("Данните са се променили след прегледа. Прегледайте отново.")


@dataclass
class PlannedCharge:
    unit: Unit
    charge_type: ChargeType
    amount: Decimal
    basis: str
    due_date: date
    status: Literal["new", "exists", "mismatch"]
    existing_amount: Decimal | None = None


@dataclass
class GenerationResult:
    building: Building
    period: Period
    lines: list[PlannedCharge]
    errors: list[str]
    dry_run: bool
    created: int = 0
    fingerprint: str = ""

    @property
    def ok(self) -> bool:
        return not self.errors

    @property
    def new_lines(self) -> list[PlannedCharge]:
        return [line for line in self.lines if line.status == "new"]

    @property
    def mismatches(self) -> list[PlannedCharge]:
        return [line for line in self.lines if line.status == "mismatch"]

    @property
    def fund_totals(self) -> list[tuple[Fund, Decimal]]:
        totals: dict[int, list] = {}
        for line in self.lines:
            fund = line.charge_type.fund
            entry = totals.setdefault(fund.pk, [fund, Decimal("0.00")])
            entry[1] += line.amount
        return [(fund, total) for fund, total in totals.values()]

    @property
    def type_totals(self) -> list[tuple[ChargeType, Decimal]]:
        totals: dict[int, list] = {}
        for line in self.lines:
            entry = totals.setdefault(line.charge_type.pk, [line.charge_type, Decimal("0.00")])
            entry[1] += line.amount
        return [(ct, total) for ct, total in totals.values()]

    @property
    def grand_total(self) -> Decimal:
        return sum((line.amount for line in self.lines), Decimal("0.00"))


def create_default_funds(building: Building) -> list[tuple[Fund, bool]]:
    return [Fund.objects.get_or_create(building=building, name=name) for name in DEFAULT_FUND_NAMES]


def _plan(building: Building, period: Period) -> GenerationResult:
    lines: list[PlannedCharge] = []
    errors: list[str] = []
    existing = {
        (c.unit_id, c.charge_type_id): c.amount
        for c in Charge.objects.filter(
            period__year=period.year,
            period__month=period.month,
            charge_type__building=building,
        )
    }
    charge_types = (
        ChargeType.objects.filter(building=building, is_active=True)
        .select_related("fund")
        .prefetch_related("units", "excluded_units")
    )
    for ct in charge_types:
        try:
            calculated = calculate(ct, period)
        except CalculationError as exc:
            errors.append(str(exc))
            continue
        if not calculated:
            continue
        if ct.frequency == Frequency.ONCE:
            charged_elsewhere = set(
                Charge.objects.filter(charge_type=ct)
                .exclude(period__year=period.year, period__month=period.month)
                .values_list("unit_id", flat=True)
            )
            calculated = [line for line in calculated if line.unit.pk not in charged_elsewhere]
            due = ct.due_date
        else:
            due = date(period.year, period.month, ct.due_day)
        for unit, amount, basis in calculated:
            stored = existing.get((unit.pk, ct.pk))
            if stored is None:
                status, existing_amount = "new", None
            elif stored == amount:
                status, existing_amount = "exists", stored
            else:
                status, existing_amount = "mismatch", stored
            lines.append(PlannedCharge(unit, ct, amount, basis, due, status, existing_amount))
    digest = hashlib.sha256()
    digest.update(f"{period.year}-{period.month:02d}|{building.pk}".encode())
    new_keys = sorted(
        (ln.unit.pk, ln.charge_type.pk, str(ln.amount)) for ln in lines if ln.status == "new"
    )
    digest.update(repr(new_keys).encode())
    digest.update(repr(sorted(errors)).encode())
    return GenerationResult(
        building=building,
        period=period,
        lines=lines,
        errors=errors,
        dry_run=True,
        fingerprint=digest.hexdigest(),
    )


def _existing_period(period: Period) -> Period | None:
    return Period.objects.filter(year=period.year, month=period.month).first()


def generate_charges(
    building: Building,
    period: Period,
    *,
    dry_run: bool,
    expected_fingerprint: str | None = None,
) -> GenerationResult:
    stored = _existing_period(period)
    if stored is not None and stored.is_closed:
        raise PeriodClosedError(stored)
    result = _plan(building, period)
    if dry_run:
        return result
    if result.errors:
        raise BillingError("Начисляването е отказано: " + "; ".join(result.errors))
    try:
        with transaction.atomic():
            locked_period, _ = Period.objects.get_or_create(year=period.year, month=period.month)
            locked_period = Period.objects.select_for_update().get(pk=locked_period.pk)
            if locked_period.is_closed:
                raise PeriodClosedError(locked_period)
            # Same lock as ChargeType.clean: an amount edit and a run serialize.
            list(
                ChargeType.objects.select_for_update()
                .filter(building=building, is_active=True)
                .order_by("pk")
            )
            result = _plan(building, locked_period)
            if expected_fingerprint is not None and expected_fingerprint != result.fingerprint:
                raise PreviewStaleError()
            if result.errors:
                raise BillingError("Начисляването е отказано: " + "; ".join(result.errors))
            new_lines = result.new_lines
            Charge.objects.bulk_create(
                [
                    Charge(
                        unit=line.unit,
                        period=locked_period,
                        charge_type=line.charge_type,
                        amount=line.amount,
                        due_date=line.due_date,
                        basis=line.basis,
                    )
                    for line in new_lines
                ]
            )
            from apps.payments.services import allocate_units

            allocate_units(sorted({line.unit.pk for line in new_lines}))
    except DatabaseError as exc:
        raise BillingError(f"Неуспешен запис на начисленията, нищо не е записано: {exc}") from exc
    result.dry_run = False
    result.created = len(new_lines)
    return result


def fund_min_warnings(fund: Fund, on_date: date | None = None) -> list[tuple[Unit, Decimal]]:
    minimum = fund.min_monthly_per_unit
    if minimum is None:
        return []
    on_date = on_date or timezone.localdate()
    types = (
        ChargeType.objects.filter(fund=fund, is_active=True, valid_from__lte=on_date)
        .exclude(valid_to__lt=on_date)
        .prefetch_related("units", "excluded_units")
    )
    sums: dict[int, Decimal] = {}
    for ct in types:
        try:
            equivalents = monthly_equivalents(ct)
        except CalculationError:
            continue
        for unit_id, value in equivalents.items():
            sums[unit_id] = sums.get(unit_id, Decimal(0)) + value
    units = Unit.objects.filter(entrance__building_id=fund.building_id, is_active=True)
    below = []
    for unit in units.select_related("entrance"):
        total = sums.get(unit.pk, Decimal(0)).quantize(CENT)
        if total < minimum:
            below.append((unit, total))
    return below
