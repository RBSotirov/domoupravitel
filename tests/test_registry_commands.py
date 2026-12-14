from datetime import date
from decimal import Decimal
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings

from apps.registry.models import Building, Occupancy, Person, Unit
from apps.registry.reports import ideal_share_report

HEADER = "entrance,number,floor,kind,area_m2,ideal_share_pct,residents_count\n"


def csv_file(tmp_path, text):
    path = tmp_path / "units.csv"
    path.write_text(text, encoding="utf-8")
    return str(path)


def test_import_units_command(building, entrance, tmp_path, capsys):
    path = csv_file(tmp_path, HEADER + "А,1,1,apartment,50,100,0\n")
    call_command("import_units", building.pk, path)
    assert Unit.objects.count() == 1
    assert "Идеални части: 100.0000 %" in capsys.readouterr().out


def test_import_units_command_dry_run(building, entrance, tmp_path, capsys):
    call_command(
        "import_units",
        building.pk,
        csv_file(tmp_path, HEADER + "А,1,1,apartment,50,100,0\n"),
        "--dry-run",
    )
    assert Unit.objects.count() == 0
    assert "dry-run" in capsys.readouterr().out


def test_import_units_command_errors(building, entrance, tmp_path, capsys):
    path = csv_file(tmp_path, HEADER + "А,1,x,apartment,50,100,0\n")
    with pytest.raises(CommandError, match="Нищо не е записано"):
        call_command("import_units", building.pk, path)
    assert "ред 2, поле floor" in capsys.readouterr().err
    assert Unit.objects.count() == 0


def test_import_units_command_missing_building(db, tmp_path):
    with pytest.raises(CommandError, match="Няма сграда с id 999"):
        call_command("import_units", 999, csv_file(tmp_path, HEADER))


def test_import_units_command_missing_file(building, tmp_path):
    with pytest.raises(CommandError):
        call_command("import_units", building.pk, str(tmp_path / "nope.csv"))


def test_check_registry_no_buildings(db, capsys):
    call_command("check_registry")
    assert "Няма въведени сгради." in capsys.readouterr().out


def owned(unit, person):
    Occupancy.objects.create(unit=unit, person=person, role="owner", valid_from=date(2000, 1, 1))


def test_check_registry_ok_exit_0(building, make_unit, make_person):
    owned(make_unit("100.0000"), make_person())
    call_command("check_registry")


def test_check_registry_share_off_fails(building, make_unit, make_person):
    owned(make_unit("90.0000"), make_person())
    with pytest.raises(CommandError):
        call_command("check_registry")


def test_check_registry_unit_without_owner_fails(building, make_unit):
    make_unit("100.0000")
    with pytest.raises(CommandError):
        call_command("check_registry")


def test_check_registry_inactive_unit_without_owner_ok(building, make_unit, make_person):
    owned(make_unit("100.0000"), make_person())
    make_unit("0.0000", is_active=False)
    call_command("check_registry")


def test_seed_demo_refuses_without_debug(db):
    with override_settings(DEBUG=False), pytest.raises(CommandError):
        call_command("seed_demo")
    assert Building.objects.count() == 0


@override_settings(DEBUG=True)
def test_seed_demo_idempotent_and_100(db):
    call_command("seed_demo")
    counts = (Unit.objects.count(), Person.objects.count(), Occupancy.objects.count())
    call_command("seed_demo")
    assert (Unit.objects.count(), Person.objects.count(), Occupancy.objects.count()) == counts
    assert counts[0] == 12
    report = ideal_share_report(Building.objects.get(name="Демо блок"))
    assert report.total == Decimal("100.0000")


@override_settings(DEBUG=False)
def test_seed_demo_force_then_check_registry_ok(db):
    call_command("seed_demo", "--force")
    call_command("check_registry")


@override_settings(DEBUG=True)
def test_seed_demo_billing_idempotent_and_generates(db):
    from apps.billing.models import Charge, ChargeType, Fund

    call_command("seed_demo")
    call_command("seed_demo")
    assert Fund.objects.count() == 3
    assert ChargeType.objects.count() == 4
    for charge_type in ChargeType.objects.all():
        charge_type.full_clean()

    call_command("generate_charges", "2026-01")
    call_command("generate_charges", "2026-02")

    def total(period_month, **filters):
        qs = Charge.objects.filter(period__month=period_month, **filters)
        return sum((c.amount for c in qs), Decimal("0"))

    def of(prefix, month=1):
        return Charge.objects.filter(period__month=month, charge_type__name__startswith=prefix)

    assert of("Поддръжка").count() == 12
    assert of("Асансьор").count() == 10
    assert total(1, charge_type__name__startswith="Асансьор") == Decimal("40.00")
    roof = {c.unit.number: c.amount for c in of("Ремонт")}
    assert sum(roof.values()) == Decimal("1200.00")
    assert (roof["1"], roof["М1"], roof["Г1"]) == (
        Decimal("102.00"),
        Decimal("144.00"),
        Decimal("36.00"),
    )
    assert total(1) == Decimal("1396.00")
    assert not of("Ремонт", 2).exists()
    assert total(2) == Decimal("196.00")


@override_settings(DEBUG=True)
def test_seed_demo_payments_idempotent(db):
    from django.db.models import Sum
    from django.utils import timezone

    from apps.billing.models import Charge
    from apps.payments.balances import building_balances, debtors
    from apps.payments.models import Payment

    call_command("seed_demo")
    call_command("seed_demo")
    assert Payment.objects.count() == 5
    assert Payment.objects.filter(is_cancelled=True).count() == 1
    assert Payment.objects.get(method="cash").receipt_number == "2026-0001"
    building = Building.objects.get(name="Демо блок")
    today = timezone.localdate()
    balances = building_balances(building, today)
    assert any(b.advance == Decimal("50.00") for b in balances)
    assert debtors(building, today)[0]
    for balance in balances:
        assert balance.charged - balance.paid + balance.advance == balance.due
    for payment in Payment.objects.annotate(total=Sum("allocations__amount")):
        assert (payment.total or Decimal("0.00")) <= payment.amount
    for charge in Charge.objects.annotate(total=Sum("allocations__amount")):
        assert (charge.total or Decimal("0.00")) <= charge.amount


@override_settings(DEBUG=True)
def test_seed_demo_expenses_idempotent(db):
    from apps.expenses.models import Expense, ExpenseCategory, FundOpeningBalance

    call_command("seed_demo")
    call_command("seed_demo")
    assert ExpenseCategory.objects.count() == 3
    assert FundOpeningBalance.objects.count() == 3
    assert Expense.objects.count() == 5
    assert Expense.objects.filter(is_cancelled=True).count() == 1


@override_settings(DEBUG=True)
def test_seed_demo_reports_reconcile(db):
    from apps.expenses.reports import fund_balances, monthly_report

    call_command("seed_demo")
    building = Building.objects.get(name="Демо блок")
    jan = monthly_report(building, 2026, 1)
    feb = monthly_report(building, 2026, 2)
    for report in (jan, feb):
        balances = fund_balances(building, report.last)
        assert report.grand_closing == balances.total
        assert [row.closing for row in report.rows] == [row.balance for row in balances.rows]
    assert feb.grand_opening == jan.grand_closing
    assert jan.totals.initial == Decimal("450.00")  # 100.00 + 50.00 + 300.00
    assert jan.totals.expenses == Decimal("125.60")  # 45.60 + 80.00
    # 120.00 + 51.30 + 30.00: the wrong-fund expense is only cancelled later, in a later month
    assert feb.totals.expenses == Decimal("201.30")


@override_settings(DEBUG=True)
def test_seed_demo_accounts_debug_only(db):
    out = StringIO()
    call_command("seed_demo", stdout=out)
    text = out.getvalue()
    assert "demo-ivan" in text and "Demo-Ivan-2026!" in text
    assert "demo-maria" in text and "Demo-Maria-2026!" in text


@override_settings(DEBUG=True)
def test_seed_demo_accounts_idempotent(db, django_user_model):
    from apps.accounts.models import OwnerAccount

    call_command("seed_demo")
    call_command("seed_demo")
    assert OwnerAccount.objects.count() == 2
    assert django_user_model.objects.count() == 2


@override_settings(DEBUG=False)
def test_seed_demo_force_without_debug_creates_no_users(db, django_user_model):
    out = StringIO()
    call_command("seed_demo", "--force", stdout=out)
    assert django_user_model.objects.count() == 0
    assert "demo-ivan" not in out.getvalue()


@override_settings(DEBUG=True)
def test_seed_demo_account_can_log_in(db, client):
    call_command("seed_demo")
    response = client.post(
        "/accounts/login/", {"username": "demo-ivan", "password": "Demo-Ivan-2026!"}
    )
    assert response.status_code == 302
    page = client.get("/my/").content.decode()
    assert "А / 1" in page and "А / М1" in page and "Б / 7" not in page


@override_settings(DEBUG=True)
def test_seed_demo_community_idempotent(db):
    from apps.community.models import Announcement, Issue, Repair

    call_command("seed_demo")
    call_command("seed_demo")
    assert Announcement.objects.count() == 2
    assert Repair.objects.count() == 2
    assert Issue.objects.count() == 2
    done = Repair.objects.get(status="done")
    expenses = list(done.expenses.all())
    assert len(expenses) == 1 and not expenses[0].is_cancelled
    assert expenses[0].fund == done.fund and done.actual_cost == expenses[0].amount
    assert done.status_changes.count() == 1


@override_settings(DEBUG=False)
def test_seed_demo_community_skips_issues_without_users(db):
    from apps.community.models import Announcement, Issue, Repair

    out = StringIO()
    call_command("seed_demo", "--force", stdout=out)
    assert Announcement.objects.count() == 2 and Repair.objects.count() == 2
    assert Issue.objects.count() == 0 and "пропуснат" in out.getvalue()
