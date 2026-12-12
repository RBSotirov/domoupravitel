from datetime import date
from decimal import Decimal

import pytest

from apps.registry.models import Building, Occupancy
from apps.registry.reports import ideal_share_report, units_without_owner

D = Decimal


def test_report_exact_100(building, make_unit):
    make_unit("60.0000")
    make_unit("40.0000")
    report = ideal_share_report(building)
    assert (report.total, report.diff, report.units_count, report.ok) == (
        D("100.0000"),
        D("0.0000"),
        2,
        True,
    )


def test_report_under(building, make_unit):
    make_unit("96.5000")
    report = ideal_share_report(building)
    assert report.diff == D("3.5000")
    assert not report.ok


def test_report_over(building, make_unit):
    make_unit("100.0000")
    make_unit("0.5000")
    report = ideal_share_report(building)
    assert report.diff == D("-0.5000")
    assert not report.ok


@pytest.mark.parametrize(
    ("delta", "ok"),
    [("0.0010", True), ("-0.0010", True), ("0.0011", False)],
)
def test_report_within_tolerance(building, make_unit, delta, ok):
    make_unit("50.0000")
    make_unit(D("50.0000") + D(delta))
    assert ideal_share_report(building).ok is ok


def test_report_ignores_inactive_units(building, make_unit):
    make_unit("100.0000")
    make_unit("5.0000", is_active=False)
    report = ideal_share_report(building)
    assert report.ok
    assert (report.inactive_count, report.inactive_total) == (1, D("5.0000"))


def test_report_empty_building_not_ok(building):
    report = ideal_share_report(building)
    assert report.total == D("0.0000")
    assert not report.ok


def test_report_other_building_ignored(building, make_unit):
    make_unit("100.0000")
    other = Building.objects.create(name="Друг блок", address="ул. Друга 2")
    assert ideal_share_report(other).units_count == 0


def test_unit_save_not_blocked_when_sum_off(building, make_unit):
    make_unit("60.0000")
    assert not ideal_share_report(building).ok


def test_units_without_owner_ignores_ended_and_tenant(building, make_unit, make_person):
    owned, ended, tenant_only = make_unit(), make_unit(), make_unit()
    inactive = make_unit(is_active=False)
    person = make_person()
    day = date(2026, 6, 1)
    Occupancy.objects.create(unit=owned, person=person, role="owner", valid_from=date(2026, 1, 1))
    Occupancy.objects.create(
        unit=ended,
        person=person,
        role="owner",
        valid_from=date(2026, 1, 1),
        valid_to=date(2026, 2, 1),
    )
    Occupancy.objects.create(
        unit=tenant_only, person=person, role="tenant", valid_from=date(2026, 1, 1)
    )
    assert set(units_without_owner(building, day)) == {ended, tenant_only}
    assert inactive not in units_without_owner(building, day)
