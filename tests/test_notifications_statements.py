from datetime import date
from decimal import Decimal
from io import StringIO

import pytest
from django.core import mail
from django.core.management import CommandError, call_command
from django.urls import reverse

from apps.accounts.templatetags.accounts_money import eur
from apps.notifications.models import OutgoingEmail
from apps.notifications.statements import StatementError, send_statements
from apps.payments.balances import unit_balance
from apps.payments.services import cancel_payment

pytestmark = pytest.mark.usefixtures("fixed_today")

TODAY = date(2027, 6, 30)
PERMISSION = "notifications.send_statements"


@pytest.fixture
def setup(make_person, make_owner_account, make_unit, own, make_charge, make_charge_type):
    person = make_person(full_name="Петър Собственик", email="petar@example.com")
    unit = make_unit()
    own(unit, person)
    account = make_owner_account(person, username="petar")
    charge_type = make_charge_type(name="Текущи разходи")
    make_charge(unit, (2027, 6), charge_type, Decimal("10.00"), date(2027, 6, 10))
    return account, unit


def run_command(*args):
    out = StringIO()
    call_command("send_monthly_statements", "--year", "2027", "--month", "6", *args, stdout=out)
    return out.getvalue()


def test_statement_numbers_match_balances(setup, make_payment):
    account, unit = setup
    make_payment(unit, Decimal("4.00"), date(2027, 6, 12))
    run_command()
    balance = unit_balance(unit, TODAY)
    body = mail.outbox[0].body
    for value in (balance.charged, balance.paid, balance.due, balance.overdue, balance.advance):
        assert eur(value) in body
    assert mail.outbox[0].to == ["petar@example.com"]


def test_statement_amounts_two_decimals_euro(setup):
    run_command()
    assert "10,00 €" in mail.outbox[0].body
    assert "10,00 €" in mail.outbox[0].alternatives[0][0]


def test_statement_lists_month_charges_and_payments(setup, make_payment):
    _, unit = setup
    make_payment(unit, Decimal("4.00"), date(2027, 6, 12))
    run_command()
    body = mail.outbox[0].body
    assert "Текущи разходи" in body and "4,00 €" in body and "12.06.2027" in body


def test_cancelled_payment_without_reason(setup, make_payment):
    _, unit = setup
    payment = make_payment(unit, Decimal("4.00"), date(2027, 6, 12))
    cancel_payment(payment, user=None, reason="ТАЙНА-ПРИЧИНА")
    run_command()
    body = mail.outbox[0].body
    assert "анулирано" in body and "ТАЙНА-ПРИЧИНА" not in body


def test_statement_no_foreign_units_or_names(
    setup, make_person, make_unit, own, make_charge, make_charge_type
):
    other_person = make_person(full_name="Чужд Собственик", email="other@example.com")
    other_unit = make_unit()
    own(other_unit, other_person)
    make_charge(other_unit, (2027, 6), make_charge_type(), Decimal("77.00"), date(2027, 6, 10))
    run_command()
    body = mail.outbox[0].body
    assert "Чужд Собственик" not in body and "Петър Собственик" not in body
    assert "77,00" not in body


def test_one_email_per_account_with_two_units(setup, make_unit, own):
    account, _ = setup
    own(make_unit(), account.person)
    run_command()
    assert len(mail.outbox) == 1
    assert mail.outbox[0].body.count("Обект ") == 2


def test_pref_off_no_statement(setup):
    account, _ = setup
    account.email_statements = False
    account.save()
    run_command()
    assert mail.outbox == []


def test_second_run_sends_nothing(setup):
    run_command()
    out = run_command()
    assert len(mail.outbox) == 1
    assert "вече изпратено" in out
    assert OutgoingEmail.objects.count() == 1


def test_resend_sends_again(setup):
    run_command()
    run_command("--resend")
    assert len(mail.outbox) == 2


def test_dry_run_writes_nothing(setup):
    out = run_command("--dry-run")
    assert "dry-run: нищо не се изпраща." in out and "petar" in out
    assert OutgoingEmail.objects.count() == 0 and mail.outbox == []


def test_building_filter(setup, building):
    run_command("--building", str(building.pk))
    assert len(mail.outbox) == 1


def test_future_month_refused(setup):
    with pytest.raises(StatementError):
        send_statements(2027, 7, today=TODAY)
    with pytest.raises(CommandError, match="Месецът още не е започнал."):
        call_command("send_monthly_statements", "--year", "2027", "--month", "7")


def test_bad_building_command_error(setup):
    with pytest.raises(CommandError, match="Няма сграда с id 999."):
        run_command("--building", "999")


def test_statements_without_public_url_refused(setup, settings):
    settings.PUBLIC_URL = ""
    with pytest.raises(CommandError, match="DJANGO_PUBLIC_URL"):
        run_command()
    assert OutgoingEmail.objects.count() == 0


def statements_url(building):
    return reverse("admin:notifications_building_statements", args=[building.pk])


def test_admin_preview_lists_recipients_without_sending(setup, building, admin_client):
    response = admin_client.post(
        statements_url(building), {"action": "preview", "month": "2027-06"}
    )
    page = response.content.decode()
    assert "petar@example.com" in page and "Получатели: 1" in page
    assert mail.outbox == [] and OutgoingEmail.objects.count() == 0


def test_admin_confirm_sends(setup, building, admin_client):
    response = admin_client.post(
        statements_url(building), {"action": "confirm", "month": "2027-06"}, follow=True
    )
    assert "Изпратени: 1, неуспешни: 0, вече изпратени: 0" in response.content.decode()
    assert len(mail.outbox) == 1


def test_admin_requires_permission(setup, building, client, django_user_model, otp_login):
    staff = django_user_model.objects.create_user("clerk", password="x", is_staff=True)
    otp_login(client, staff)
    assert client.get(statements_url(building)).status_code == 403
