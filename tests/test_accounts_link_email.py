import re

import pytest
from django.contrib.auth.models import Permission
from django.core import mail
from django.core.management import call_command
from django.urls import reverse

from apps.accounts import services
from apps.accounts.models import Invitation
from apps.notifications.models import OutgoingEmail
from apps.notifications.services import MASK

LIST = "admin:registry_person_changelist"
SEND = "admin:accounts_person_send_link"
FAILING = "tests.email_backends.FailingBackend"

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def person(make_person):
    return make_person(email="ivan@example.com")


def run(client, action, person):
    return client.post(
        reverse(LIST), {"action": action, "_selected_action": [person.pk]}, follow=False
    )


def form_values(response):
    html = response.content.decode()
    return {
        name: re.search(rf'name="{name}" value="([^"]*)"', html)
        for name in ("token", "purpose", "person")
    }


def issue_page(client, person, action="create_invitation_action"):
    response = run(client, action, person)
    assert response.status_code == 200
    found = form_values(response)
    return response, {name: match.group(1) for name, match in found.items() if match}


def send(client, data, follow=True):
    return client.post(reverse(SEND), data, follow=follow)


def test_link_page_offers_email_button(admin_client, person):
    response, data = issue_page(admin_client, person)
    assert "Изпрати по email до ivan@example.com" in response.content.decode()
    assert set(data) == {"token", "purpose", "person"}


def test_link_page_no_email_no_button(admin_client, make_person):
    response, data = issue_page(admin_client, make_person(email=""))
    assert data == {}
    assert "Лицето няма email." in response.content.decode()


def test_send_link_button_sends_once(admin_client, person):
    _, data = issue_page(admin_client, person)
    first = send(admin_client, data)
    assert "Писмото е изпратено до ivan@example.com." in first.content.decode()
    second = send(admin_client, data)
    assert "вече е изпратен" in second.content.decode()
    assert len(mail.outbox) == 1


def test_no_plain_token_in_db_after_send(admin_client, person):
    _, data = issue_page(admin_client, person)
    send(admin_client, data)
    row = OutgoingEmail.objects.get()
    assert data["token"] not in row.body + row.html_body + row.subject + row.last_error
    assert MASK in row.body
    assert row.has_secret and row.status == "sent"
    sent = mail.outbox[0]
    assert f"https://app.example.com/accounts/invite/{data['token']}/" in sent.body
    assert sent.to == ["ivan@example.com"]


def test_no_plain_token_after_failed_send(admin_client, person, settings):
    settings.EMAIL_BACKEND = FAILING
    _, data = issue_page(admin_client, person)
    response = send(admin_client, data)
    page = response.content.decode()
    assert "Изпращането не успя" in page and "Генерирайте нов линк" in page
    row = OutgoingEmail.objects.get()
    assert row.status == "failed"
    assert data["token"] not in row.body + row.last_error
    assert "secret-password" not in page


def test_failed_link_email_not_retried(admin_client, person, settings):
    settings.EMAIL_BACKEND = FAILING
    _, data = issue_page(admin_client, person)
    send(admin_client, data)
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    call_command("send_pending_emails")
    assert OutgoingEmail.objects.get().status == "failed"
    assert mail.outbox == []


def test_invite_email_to_invitation_email(admin_client, person):
    _, data = issue_page(admin_client, person)
    send(admin_client, data)
    assert mail.outbox[0].to == [Invitation.objects.get().email]


def test_reset_email_to_account_email_and_link_works_once(
    admin_client, client, person, make_owner_account
):
    account = make_owner_account(person)
    account.user.email = "account@example.com"
    account.user.save()
    _, data = issue_page(admin_client, person, "create_password_reset_action")
    send(admin_client, data)
    sent = mail.outbox[0]
    assert sent.to == ["account@example.com"]
    path = re.search(r"https://app.example.com(/accounts/reset/[\w-]+/)", sent.body).group(1)
    client.get(path)
    first = {"new_password1": "Nova-Parola-987!", "new_password2": "Nova-Parola-987!"}
    done = client.post("/accounts/reset/", first)
    assert done.status_code == 302
    account.user.refresh_from_db()
    assert account.user.check_password("Nova-Parola-987!")
    client.get(path)
    second = {"new_password1": "Druga-Parola-555!", "new_password2": "Druga-Parola-555!"}
    again = client.post("/accounts/reset/", second)
    assert "вече е използван" in again.content.decode()


def test_send_link_requires_permission(client, person, django_user_model, otp_login):
    staff = django_user_model.objects.create_user("clerk", password="x", is_staff=True)
    staff.user_permissions.add(Permission.objects.get(codename="view_person"))
    otp_login(client, staff)
    issued = services.create_invitation(person, created_by=None)
    response = client.post(
        reverse(SEND),
        {"token": issued.raw_token, "purpose": "invite", "person": person.pk},
    )
    assert response.status_code == 403
    assert mail.outbox == []


def test_send_link_get_not_allowed(admin_client):
    assert admin_client.get(reverse(SEND)).status_code == 405


def test_send_link_wrong_person_refused(admin_client, person, make_person):
    _, data = issue_page(admin_client, person)
    data["person"] = str(make_person().pk)
    response = send(admin_client, data)
    assert "Линкът е за друго лице." in response.content.decode()
    assert mail.outbox == []


def test_send_link_used_link_refused(admin_client, person):
    _, data = issue_page(admin_client, person)
    Invitation.objects.update(revoked_at=Invitation.objects.get().created_at)
    response = send(admin_client, data)
    assert "Линкът вече не е валиден" in response.content.decode()
    assert mail.outbox == []


def test_send_link_without_public_url_refused(admin_client, person, settings):
    _, data = issue_page(admin_client, person)
    settings.PUBLIC_URL = ""
    response = send(admin_client, data)
    assert "Липсва DJANGO_PUBLIC_URL" in response.content.decode()
    assert not OutgoingEmail.objects.exists()


def test_link_page_without_public_url_shows_reason(admin_client, person, settings):
    settings.PUBLIC_URL = ""
    response, data = issue_page(admin_client, person)
    assert data == {}
    assert "Липсва DJANGO_PUBLIC_URL" in response.content.decode()
