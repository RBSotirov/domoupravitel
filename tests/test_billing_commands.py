import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.billing.models import Charge, Fund, Period
from apps.registry.models import Building


def test_create_default_funds_command_idempotent(building, capsys):
    call_command("create_default_funds", building.pk)
    assert "създаден" in capsys.readouterr().out
    call_command("create_default_funds", building.pk)
    assert "вече съществува" in capsys.readouterr().out
    assert Fund.objects.count() == 3


def test_create_default_funds_missing_building(db):
    with pytest.raises(CommandError):
        call_command("create_default_funds", 999)


def test_generate_command_creates_period_and_charges(building, make_unit, make_charge_type, capsys):
    make_unit()
    make_charge_type()
    call_command("generate_charges", "2027-01")
    assert Period.objects.count() == 1
    assert Charge.objects.count() == 1
    assert "Нови: 1" in capsys.readouterr().out


def test_generate_command_dry_run_no_period_no_charges(
    building, make_unit, make_charge_type, capsys
):
    make_unit()
    make_charge_type()
    call_command("generate_charges", "2027-01", "--dry-run")
    assert Period.objects.count() == 0
    assert Charge.objects.count() == 0
    assert "Нови: 1" in capsys.readouterr().out


def test_generate_command_closed_period_refuses(building, make_unit, make_charge_type):
    make_unit()
    make_charge_type()
    Period.objects.create(year=2027, month=1, is_closed=True)
    with pytest.raises(CommandError, match="затворен"):
        call_command("generate_charges", "2027-01")
    assert Charge.objects.count() == 0


def test_generate_command_bad_month(building):
    with pytest.raises(CommandError, match="YYYY-MM"):
        call_command("generate_charges", "2027-13")


def test_generate_command_requires_building_when_many(building):
    Building.objects.create(name="Друг блок", address="ул. Друга 2")
    with pytest.raises(CommandError, match="--building"):
        call_command("generate_charges", "2027-01")
    call_command("generate_charges", "2027-01", "--building", building.pk)


def test_generate_command_no_buildings(db):
    with pytest.raises(CommandError, match="Няма сгради"):
        call_command("generate_charges", "2027-01")


def test_generate_command_reports_mismatch(building, make_unit, make_charge_type, capsys):
    make_unit()
    ct = make_charge_type()
    call_command("generate_charges", "2027-01")
    type(ct).objects.filter(pk=ct.pk).update(amount="12.00")
    capsys.readouterr()
    call_command("generate_charges", "2027-01")
    out = capsys.readouterr().out
    assert "разлики: 1" in out
    assert "ВНИМАНИЕ" in out
    assert Charge.objects.get().amount == 10
