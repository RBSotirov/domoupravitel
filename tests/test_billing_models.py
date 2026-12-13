from datetime import date
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from apps.billing.models import Charge, ChargeType, Fund, Period
from apps.registry.models import Building, Entrance


def test_fund_unique_name_per_building(building, make_fund):
    make_fund(name="Поддръжка")
    with pytest.raises(IntegrityError), transaction.atomic():
        Fund.objects.create(building=building, name="Поддръжка")
    other = Building.objects.create(name="Друг блок", address="ул. Друга 2")
    Fund.objects.create(building=other, name="Поддръжка")


def build_type(building, fund, **kwargs):
    defaults = {
        "building": building,
        "fund": fund,
        "name": "Тест",
        "frequency": "monthly",
        "amount_mode": "rate",
        "method": "per_unit",
        "amount": Decimal("10.00"),
        "valid_from": date(2027, 1, 1),
        "due_day": 10,
    }
    return ChargeType(**{**defaults, **kwargs})


@pytest.mark.parametrize(
    "kwargs, field",
    [
        ({"method": "ideal_share"}, "method"),  # rate + ideal_share
        ({"amount_mode": "total", "method": "per_unit"}, "method"),  # total + per_unit
        ({"due_day": None}, "due_day"),
        ({"frequency": "once", "due_day": None, "due_date": None}, "due_date"),
        ({"valid_to": date(2026, 12, 31)}, "valid_to"),  # before valid_from
        ({"valid_to": date(2027, 3, 15)}, "valid_to"),  # not month end
        ({"min_floor": 1}, "min_floor"),  # filter field with scope all
        ({"scope": "filter", "kinds": ["nope"]}, "kinds"),
    ],
)
def test_chargetype_clean(building, make_fund, kwargs, field):
    with pytest.raises(ValidationError) as exc:
        build_type(building, make_fund(), **kwargs).clean()
    assert field in exc.value.message_dict


def test_chargetype_clean_foreign_fund_and_entrance(building, make_fund):
    other = Building.objects.create(name="Друг блок", address="ул. Друга 2")
    foreign_fund = Fund.objects.create(building=other, name="Чужд")
    foreign_entrance = Entrance.objects.create(building=other, name="В")
    with pytest.raises(ValidationError) as exc:
        build_type(building, foreign_fund).clean()
    assert "fund" in exc.value.message_dict
    with pytest.raises(ValidationError) as exc:
        build_type(building, make_fund(), scope="filter", entrance=foreign_entrance).clean()
    assert "entrance" in exc.value.message_dict


@pytest.mark.parametrize(
    "kwargs",
    [
        {},
        {"amount_mode": "total", "method": "ideal_share"},
        {"frequency": "once", "due_day": None, "due_date": date(2027, 2, 28)},
        {"valid_to": date(2027, 2, 28)},
        {"scope": "filter", "kinds": ["garage"], "min_floor": 1},
    ],
)
def test_chargetype_clean_ok_combinations(building, make_fund, kwargs):
    build_type(building, make_fund(), **kwargs).clean()


def make_charge(unit, period, charge_type, amount="10.00"):
    return Charge.objects.create(
        unit=unit,
        period=period,
        charge_type=charge_type,
        amount=Decimal(amount),
        due_date=date(2027, 1, 10),
        basis="тест",
    )


def test_chargetype_locked_fields_after_charges(make_charge_type, make_unit, make_fund):
    ct = make_charge_type()
    period = Period.objects.create(year=2027, month=1)
    make_charge(make_unit(), period, ct)

    ct.amount = Decimal("11.00")
    with pytest.raises(ValidationError) as exc:
        ct.full_clean()
    assert "amount" in exc.value.message_dict

    ct.refresh_from_db()
    ct.fund = make_fund()
    with pytest.raises(ValidationError) as exc:
        ct.clean()
    assert "fund" in exc.value.message_dict

    ct.refresh_from_db()
    ct.name = "Ново име"
    ct.valid_to = date(2027, 3, 31)
    ct.clean()


def test_chargetype_valid_to_before_last_charged_period_refused(make_charge_type, make_unit):
    ct = make_charge_type()
    make_charge(make_unit(), Period.objects.create(year=2027, month=3), ct)
    ct.valid_to = date(2027, 2, 28)
    with pytest.raises(ValidationError) as exc:
        ct.clean()
    assert "03.2027" in exc.value.message_dict["valid_to"][0]


def test_period_unique(db):
    Period.objects.create(year=2027, month=1)
    with pytest.raises(IntegrityError), transaction.atomic():
        Period.objects.create(year=2027, month=1)


@pytest.mark.parametrize(
    "value, expected",
    [("2027-03", (2027, 3)), ("2027-3", (2027, 3)), ("2000-12", (2000, 12))],
)
def test_period_parse(value, expected):
    assert Period.parse(value) == expected


@pytest.mark.parametrize("value", ["", "2027", "2027-13", "2027-00", "1999-01", "2101-01", "x-y"])
def test_period_parse_invalid(value):
    with pytest.raises(ValueError):
        Period.parse(value)


def test_period_helpers(db):
    period = Period(year=2028, month=2)
    assert str(period) == "02.2028"
    assert period.first_day == date(2028, 2, 1)
    assert period.last_day == date(2028, 2, 29)


def test_charge_unique(make_charge_type, make_unit):
    ct, unit = make_charge_type(), make_unit()
    period = Period.objects.create(year=2027, month=1)
    make_charge(unit, period, ct)
    with pytest.raises(IntegrityError), transaction.atomic():
        make_charge(unit, period, ct)


def test_charge_amount_nonneg_constraint(make_charge_type, make_unit):
    ct, unit = make_charge_type(), make_unit()
    period = Period.objects.create(year=2027, month=1)
    with pytest.raises(IntegrityError), transaction.atomic():
        make_charge(unit, period, ct, amount="-1.00")


def test_chargetype_db_constraints(building, make_fund):
    fund = make_fund()
    with pytest.raises(IntegrityError), transaction.atomic():
        build_type(building, fund, method="ideal_share").save()
    with pytest.raises(IntegrityError), transaction.atomic():
        build_type(building, fund, due_day=29).save()


def test_fund_building_locked_once_charge_types_exist(building, make_fund, make_charge_type):
    fund = make_fund()
    other = Building.objects.create(name="Друг блок", address="ул. Друга 2, Тестов град")
    fund.building = other
    fund.clean()  # no charge types yet: allowed
    make_charge_type(fund=fund)
    with pytest.raises(ValidationError) as exc:
        fund.clean()
    assert "building" in exc.value.message_dict


def test_charge_type_clean_uses_fresh_fund_building(building, make_fund, make_charge_type):
    fund = make_fund()
    ct = make_charge_type(fund=fund)
    stale = type(ct).objects.select_related("fund").get(pk=ct.pk)
    other = Building.objects.create(name="Друг блок 2", address="ул. Друга 3, Тестов град")
    Fund.objects.filter(pk=fund.pk).update(building=other)
    with pytest.raises(ValidationError) as exc:
        stale.clean()
    assert "fund" in exc.value.message_dict
