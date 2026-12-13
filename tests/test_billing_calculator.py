from datetime import date
from decimal import Decimal

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.billing.calculator import (
    CalculationError,
    allocate,
    calculate,
    covered_units,
    is_due,
    monthly_equivalents,
)
from apps.billing.models import Period
from apps.registry.models import Building, Entrance, Unit

D = Decimal


@pytest.mark.parametrize(
    "method, unit_kwargs, amount, expected",
    [
        ("per_unit", {}, "12.00", "12.00"),
        ("per_resident", {"residents_count": 3}, "5.00", "15.00"),  # 3 x 5.00
        ("per_m2", {"area_m2": D("62.50")}, "0.33", "20.63"),  # 20.625 HALF_UP
        ("per_resident", {"residents_count": 0}, "5.00", "0.00"),
    ],
)
def test_rate_methods(make_unit, make_charge_type, method, unit_kwargs, amount, expected):
    unit = make_unit(**unit_kwargs)
    ct = make_charge_type(method=method, amount=D(amount))
    [line] = allocate(ct)
    got_unit, got_amount, basis = line
    assert got_unit == unit
    assert isinstance(got_amount, Decimal)
    assert got_amount == D(expected)
    assert basis


def test_rate_without_units_is_empty(make_charge_type):
    assert allocate(make_charge_type()) == []


def total_type(make_charge_type, method, amount, **kwargs):
    return make_charge_type(amount_mode="total", method=method, amount=D(amount), **kwargs)


def test_total_remainder_100_over_3(make_unit, make_charge_type):
    units = [make_unit() for _ in range(3)]
    lines = allocate(total_type(make_charge_type, "equal", "100.00"))
    # 10000 cents / 3 = 3333 + 1 leftover cent to the first unit in order
    assert [(line.unit, line.amount) for line in lines] == list(
        zip(units, [D("33.34"), D("33.33"), D("33.33")], strict=True)
    )


@pytest.mark.parametrize(
    "method, residents, areas, amount, expected",
    [
        ("per_resident", [1, 2, 0], None, "90.00", ["30.00", "60.00", "0.00"]),
        ("per_m2", None, ["50", "50", "100"], "100.00", ["25.00", "25.00", "50.00"]),
        ("equal", None, None, "10.01", ["3.34", "3.34", "3.33"]),
    ],
)
def test_total_methods(make_unit, make_charge_type, method, residents, areas, amount, expected):
    units = []
    for i in range(3):
        kwargs = {}
        if residents:
            kwargs["residents_count"] = residents[i]
        if areas:
            kwargs["area_m2"] = D(areas[i])
        units.append(make_unit(**kwargs))
    lines = allocate(total_type(make_charge_type, method, amount))
    assert [line.amount for line in lines] == [D(e) for e in expected]
    assert sum(line.amount for line in lines) == D(amount)


def test_ideal_share_sum_exact(make_unit, make_charge_type):
    for share in ("33.3333", "33.3333", "33.3334"):
        make_unit(share=share)
    lines = allocate(total_type(make_charge_type, "ideal_share", "1000.01"))
    assert sum(line.amount for line in lines) == D("1000.01")
    assert "33.3334%" in lines[2].basis


def test_zero_weight_unit_gets_zero(make_unit, make_charge_type):
    make_unit(residents_count=0)
    make_unit(residents_count=4)
    lines = allocate(total_type(make_charge_type, "per_resident", "50.00"))
    assert [line.amount for line in lines] == [D("0.00"), D("50.00")]


def test_total_zero_weight_raises(make_unit, make_charge_type):
    make_unit(residents_count=0)
    ct = total_type(make_charge_type, "per_resident", "50.00", name="Нулев вид")
    with pytest.raises(CalculationError, match="Нулев вид"):
        allocate(ct)


def test_total_without_units_raises(make_charge_type):
    with pytest.raises(CalculationError):
        allocate(total_type(make_charge_type, "equal", "50.00"))


def test_scope_all_only_active_units_of_building(make_unit, make_charge_type):
    keep = make_unit()
    make_unit(is_active=False)
    other = Building.objects.create(name="Друг блок", address="ул. Друга 2")
    other_entrance = Entrance.objects.create(building=other, name="А")
    make_unit(entrance=other_entrance)
    assert covered_units(make_charge_type()) == [keep]


def test_scope_filter(make_unit, make_charge_type, entrance, building):
    other_entrance = Entrance.objects.create(building=building, name="Б")
    a_apt = make_unit(floor=2)
    a_garage = make_unit(floor=-1, kind=Unit.Kind.GARAGE)
    b_apt = make_unit(entrance=other_entrance, floor=2)
    assert covered_units(make_charge_type(scope="filter", entrance=other_entrance)) == [b_apt]
    assert covered_units(make_charge_type(scope="filter", kinds=["garage"])) == [a_garage]
    assert covered_units(make_charge_type(scope="filter", min_floor=1)) == [a_apt, b_apt]
    combined = make_charge_type(scope="filter", min_floor=1, entrance=entrance, kinds=["apartment"])
    assert covered_units(combined) == [a_apt]


def test_min_floor_excludes_ground_floor(make_unit, make_charge_type):
    make_unit(floor=0)
    upper = make_unit(floor=1)
    assert covered_units(make_charge_type(scope="filter", min_floor=1)) == [upper]


def test_scope_manual(make_unit, make_charge_type):
    chosen = make_unit()
    make_unit()
    assert covered_units(make_charge_type(scope="manual", units=[chosen])) == [chosen]


@pytest.mark.parametrize("scope", ["all", "manual"])
def test_excluded_units_apply_to_every_scope(make_unit, make_charge_type, scope):
    kept, dropped = make_unit(), make_unit()
    ct = make_charge_type(scope=scope, units=[kept, dropped], excluded_units=[dropped])
    assert covered_units(ct) == [kept]


IS_DUE_CASES = [
    ("monthly", [(2027, m) for m in range(2, 13)] + [(2028, m) for m in range(1, 13)]),
    ("quarterly", [(y, m) for y in (2027, 2028) for m in (2, 5, 8, 11)]),
    ("semiannual", [(y, m) for y in (2027, 2028) for m in (2, 8)]),
    ("yearly", [(2027, 2), (2028, 2)]),
    ("once", [(2027, 2)]),
]


@pytest.mark.parametrize("frequency, due_months", IS_DUE_CASES)
def test_is_due(make_charge_type, frequency, due_months):
    ct = make_charge_type(
        frequency=frequency,
        valid_from=date(2027, 2, 1),
        due_day=None,
        due_date=date(2027, 3, 1),
    )
    for year in (2026, 2027, 2028):
        for month in range(1, 13):
            got = is_due(ct, Period(year=year, month=month))
            assert got == ((year, month) in due_months), (frequency, year, month)


def test_is_due_respects_valid_to(make_charge_type):
    ct = make_charge_type(valid_to=date(2027, 3, 31))
    assert is_due(ct, Period(year=2027, month=3))
    assert not is_due(ct, Period(year=2027, month=4))
    assert not is_due(ct, Period(year=2026, month=12))


def test_calculate_empty_when_not_due(make_unit, make_charge_type):
    make_unit()
    assert calculate(make_charge_type(), Period(year=2026, month=12)) == []


def test_monthly_equivalents(make_unit, make_charge_type):
    unit = make_unit()
    quarterly = make_charge_type(frequency="quarterly", amount=D("30.00"))
    assert monthly_equivalents(quarterly) == {unit.pk: D("10")}
    once = make_charge_type(frequency="once", due_day=None, due_date=date(2027, 2, 1))
    assert monthly_equivalents(once) == {}


def test_calculate_is_read_only(make_unit, make_charge_type):
    make_unit()
    ct = make_charge_type()
    with CaptureQueriesContext(connection) as ctx:
        calculate(ct, Period(year=2027, month=1))
    writes = ("INSERT", "UPDATE", "DELETE")
    assert not [q for q in ctx.captured_queries if q["sql"].lstrip().upper().startswith(writes)]
