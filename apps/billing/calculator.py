from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction
from math import floor
from typing import NamedTuple

from apps.registry.models import Unit

from .models import FREQUENCY_MONTHS, AmountMode, ChargeType, Frequency, Method, Scope

CENT = Decimal("0.01")


class CalculationError(Exception):
    """The message is user-facing (Bulgarian)."""


class Line(NamedTuple):
    unit: Unit
    amount: Decimal
    basis: str


def _month_index(d) -> int:
    return d.year * 12 + d.month - 1


def is_due(charge_type: ChargeType, period) -> bool:
    # TODO: пропорционално начисляване за част от месеца — засега цял месец.
    start = _month_index(charge_type.valid_from)
    p = period.index
    if p < start:
        return False
    if charge_type.valid_to and p > _month_index(charge_type.valid_to):
        return False
    if charge_type.frequency == Frequency.ONCE:
        return p == start
    return (p - start) % FREQUENCY_MONTHS[charge_type.frequency] == 0


def covered_units(charge_type: ChargeType) -> list[Unit]:
    units = Unit.objects.filter(entrance__building_id=charge_type.building_id, is_active=True)
    if charge_type.scope == Scope.FILTER:
        if charge_type.entrance_id:
            units = units.filter(entrance_id=charge_type.entrance_id)
        if charge_type.kinds:
            units = units.filter(kind__in=charge_type.kinds)
        if charge_type.min_floor is not None:
            units = units.filter(floor__gte=charge_type.min_floor)
    elif charge_type.scope == Scope.MANUAL:
        units = units.filter(pk__in=[u.pk for u in charge_type.units.all()])
    # TODO: Occupancy.fee_exempt (T2) не се ползва в T3 — да се реши как влияе
    # на начисляването.
    units = units.exclude(pk__in=[u.pk for u in charge_type.excluded_units.all()])
    return list(units.order_by("entrance__name", "floor", "number", "pk"))


def _quantize(value: Decimal) -> Decimal:
    return value.quantize(CENT, ROUND_HALF_UP)


def _allocate_rate(charge_type: ChargeType, units: list[Unit]) -> list[Line]:
    amount = charge_type.amount
    lines = []
    for unit in units:
        if charge_type.method == Method.PER_RESIDENT:
            qty = Decimal(unit.residents_count)
            basis = f"{unit.residents_count} обитатели × {amount}"
        elif charge_type.method == Method.PER_M2:
            qty = unit.area_m2
            basis = f"{unit.area_m2} кв. м × {amount}"
        else:
            qty = Decimal(1)
            basis = f"фиксирано {amount}"
        lines.append(Line(unit, _quantize(amount * qty), basis[:255]))
    return lines


def _weight(charge_type: ChargeType, unit: Unit) -> Decimal:
    method = charge_type.method
    if method == Method.PER_RESIDENT:
        return Decimal(unit.residents_count)
    if method == Method.PER_M2:
        return unit.area_m2
    if method == Method.IDEAL_SHARE:
        return unit.ideal_share_pct
    return Decimal(1)


def _total_basis(charge_type: ChargeType, unit: Unit, n: int, weights: list[Decimal]) -> str:
    amount = charge_type.amount
    total_weight = sum(weights, Decimal(0))
    method = charge_type.method
    if method == Method.IDEAL_SHARE:
        return f"{amount} по идеални части {unit.ideal_share_pct}%"
    if method == Method.PER_RESIDENT:
        return f"{amount} по обитатели ({unit.residents_count} от {total_weight})"
    if method == Method.PER_M2:
        return f"{amount} по площ ({unit.area_m2} от {total_weight} кв. м)"
    return f"{amount} поравно (1 от {n})"


def _allocate_total(charge_type: ChargeType, units: list[Unit]) -> list[Line]:
    # TODO: правила по чл. 51 ЗУЕС за разпределение на разходите — не са кодирани.
    weights = [_weight(charge_type, u) for u in units]
    if not units or sum(weights, Decimal(0)) == 0:
        raise CalculationError(
            f"„{charge_type.name}“: общото тегло ({charge_type.get_method_display()}) на "
            f"обхванатите обекти е 0 — няма как да се разпредели {charge_type.amount} EUR."
        )
    cents = int(charge_type.amount * 100)
    fractions = [Fraction(w) for w in weights]
    total_weight = sum(fractions, Fraction(0))
    raw = [cents * f / total_weight for f in fractions]
    base = [floor(r) for r in raw]
    remainder = cents - sum(base)
    # Largest fractional part first; ties go to the earlier unit in covered order.
    order = sorted(range(len(units)), key=lambda i: (-(raw[i] - base[i]), i))
    for i in order[:remainder]:
        base[i] += 1
    return [
        Line(
            unit,
            _quantize(Decimal(base[i]) / 100),
            _total_basis(charge_type, unit, len(units), weights)[:255],
        )
        for i, unit in enumerate(units)
    ]


def allocate(charge_type: ChargeType) -> list[Line]:
    units = covered_units(charge_type)
    if charge_type.amount_mode == AmountMode.RATE:
        return _allocate_rate(charge_type, units)
    return _allocate_total(charge_type, units)


def calculate(charge_type: ChargeType, period) -> list[Line]:
    if not is_due(charge_type, period):
        return []
    return allocate(charge_type)


def monthly_equivalents(charge_type: ChargeType) -> dict[int, Decimal]:
    if charge_type.frequency == Frequency.ONCE:
        return {}
    months = FREQUENCY_MONTHS[charge_type.frequency]
    return {line.unit.pk: line.amount / months for line in allocate(charge_type)}
