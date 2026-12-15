import re
from datetime import timedelta

import pytest
from django.core import mail

from apps.accounts.models import Invitation, PasswordResetRequest

URL = "/accounts/password/forgot/"
NEUTRAL = "Ако има такъв акаунт, изпратихме линк за нова парола"

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def account(make_person, make_owner_account):
    return make_owner_account(make_person(email="ivan@example.com"), username="ivan")


def forgot(client, identifier, ip="10.0.0.1"):
    return client.post(URL, {"identifier": identifier}, REMOTE_ADDR=ip, follow=True)


def test_login_page_links_forgot(client):
    assert URL in client.get("/accounts/login/").content.decode()


def test_same_response_existing_and_unknown(client, account):
    known = forgot(client, "ivan")
    unknown = forgot(client, "nobody-here")
    assert known.redirect_chain == unknown.redirect_chain
    assert NEUTRAL in known.content.decode() and NEUTRAL in unknown.content.decode()
    assert len(mail.outbox) == 1


def test_by_username_and_by_email(client, account):
    forgot(client, "IVAN")
    forgot(client, "Ivan@Example.com", ip="10.0.0.2")
    assert [m.to for m in mail.outbox] == [["ivan@example.com"]] * 2


def test_link_from_email_works_once(client, account):
    forgot(client, "ivan")
    path = re.search(r"https://app.example.com(/accounts/reset/[\w-]+/)", mail.outbox[0].body)
    client.get(path.group(1))
    data = {"new_password1": "Nova-Parola-987!", "new_password2": "Nova-Parola-987!"}
    assert client.post("/accounts/reset/", data).status_code == 302
    client.get(path.group(1))
    assert "вече е използван" in client.post("/accounts/reset/", data).content.decode()


def test_link_expires_after_24h(client, account, set_now):
    forgot(client, "ivan")
    invitation = Invitation.objects.get()
    set_now(invitation.created_at + timedelta(hours=25))
    assert invitation.state() == "expired"
    assert abs(invitation.expires_at - invitation.created_at - timedelta(hours=24)) < timedelta(
        seconds=1
    )


def test_staff_cannot_use_forgot(client, django_user_model):
    django_user_model.objects.create_user("boss", email="boss@example.com", is_staff=True)
    forgot(client, "boss")
    forgot(client, "boss@example.com", ip="10.0.0.2")
    assert mail.outbox == []


def test_inactive_user_gets_nothing(client, account):
    account.user.is_active = False
    account.user.save()
    forgot(client, "ivan")
    assert mail.outbox == []


def test_rate_limit_per_ip(client, account):
    for index in range(5):
        forgot(client, f"someone{index}", ip="10.0.0.9")
    forgot(client, "ivan", ip="10.0.0.9")
    assert mail.outbox == []
    forgot(client, "ivan", ip="10.0.0.8")
    assert len(mail.outbox) == 1


def test_rate_limit_per_identifier(client, account):
    for index in range(3):
        forgot(client, "ivan", ip=f"10.0.1.{index}")
    assert len(mail.outbox) == 3
    forgot(client, "ivan", ip="10.0.2.1")
    assert len(mail.outbox) == 3


def test_rate_limit_window_resets_after_hour(client, account, set_now):
    start = set_now()
    for index in range(4):
        forgot(client, "ivan", ip=f"10.0.1.{index}")
    assert len(mail.outbox) == 3
    set_now(start + timedelta(hours=1, minutes=1))
    forgot(client, "ivan", ip="10.0.3.1")
    assert len(mail.outbox) == 4


def test_throttled_same_response(client, account):
    for index in range(4):
        last = forgot(client, "ivan", ip=f"10.0.1.{index}")
    assert NEUTRAL in last.content.decode()


def test_shared_email_one_mail_per_account_with_username(
    client, account, make_person, make_owner_account
):
    make_owner_account(make_person(email="ivan@example.com"), username="maria")
    forgot(client, "ivan@example.com")
    bodies = sorted(m.body for m in mail.outbox)
    assert len(bodies) == 2
    assert any('"ivan"' in body for body in bodies) and any('"maria"' in body for body in bodies)


def test_shared_email_staff_account_excluded(client, account, django_user_model):
    django_user_model.objects.create_user("clerk", email="ivan@example.com", is_staff=True)
    forgot(client, "ivan@example.com")
    assert len(mail.outbox) == 1


def test_forgot_without_public_url_sends_nothing_same_response(client, account, settings):
    settings.PUBLIC_URL = ""
    response = forgot(client, "ivan")
    assert NEUTRAL in response.content.decode()
    assert mail.outbox == [] and not Invitation.objects.exists()


def test_reset_sent_regardless_of_prefs(client, account):
    account.email_announcements = account.email_issues = account.email_statements = False
    account.save()
    forgot(client, "ivan")
    assert len(mail.outbox) == 1


def test_throttle_stores_no_plain_identifier_or_ip(client, account):
    forgot(client, "ivan@example.com", ip="10.7.7.7")
    stored = " ".join(PasswordResetRequest.objects.values_list("key_hash", flat=True))
    assert "ivan" not in stored and "10.7.7.7" not in stored
    assert PasswordResetRequest.objects.count() == 2


def test_empty_identifier_rerenders_form(client):
    response = client.post(URL, {"identifier": ""})
    assert response.status_code == 200
