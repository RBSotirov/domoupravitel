from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from django.db.models import Exists, OuterRef

from .models import Building, Occupancy, Unit

SHARE_TARGET = Decimal("100.0000")
SHARE_TOLERANCE = Decimal("0.0010")
_QUANT = Decimal("0.0001")


@dataclass(frozen=True)
class IdealShareReport:
    building: Building
    total: Decimal  # sum of ideal_share_pct of the active units
    diff: Decimal  # SHARE_TARGET - total (positive = missing, negative = over 100)
    units_count: int  # active units
    inactive_count: int
    inactive_total: Decimal

    @property
    def ok(self) -> bool:
        return abs(self.diff) <= SHARE_TOLERANCE


def _share_units(building: Building, *, active: bool):
    return Unit.objects.filter(entrance__building=building, is_active=active)


def _sum_shares(units) -> Decimal:
    total = sum(units.values_list("ideal_share_pct", flat=True), Decimal("0"))
    return Decimal(total).quantize(_QUANT)


def ideal_share_report(building: Building) -> IdealShareReport:
    active = _share_units(building, active=True)
    inactive = _share_units(building, active=False)
    total = _sum_shares(active)
    return IdealShareReport(
        building=building,
        total=total,
        diff=(SHARE_TARGET - total).quantize(_QUANT),
        units_count=active.count(),
        inactive_count=inactive.count(),
        inactive_total=_sum_shares(inactive),
    )


def units_without_owner(building: Building, on_date: date) -> list[Unit]:
    owned = Occupancy.objects.owners().active_on(on_date).filter(unit=OuterRef("pk"))
    return list(
        _share_units(building, active=True)
        .filter(~Exists(owned))
        .select_related("entrance")
    )
