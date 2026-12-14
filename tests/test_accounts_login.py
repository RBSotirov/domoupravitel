import logging
from datetime import timedelta

import pytest
from django.test import override_settings
from django.utils import timezone

from apps.accounts.models import OwnerAccount

PASSWORD = "Test-Parola-123!"


@pytest.fixture
def account(make_person, make_owner_account):
    return make_owner_account(make_person(email="ivan@example.com"), username="ivan")


def test_login_with_username(account, login_post):
    response = login_post("ivan", PASSWORD)
    assert response.status_code == 302


def test_login_with_email(account, login_post, client):
    response = login_post("IVAN@example.com", PASSWORD)
    assert response.status_code == 302
    assert "_auth_user_id" in client.session


def test_login_with_ambiguous_email_fails(account, login_post, django_user_model, client):
    django_user_model.objects.create_user("other", email="ivan@example.com", password=PASSWORD)
    response = login_post("ivan@example.com", PASSWORD)
    assert response.status_code == 200
    assert "_auth_user_id" not in client.session


def test_inactive_user_cannot_login(account, login_post):
    account.user.is_active = False
    account.user.save()
    assert login_post("ivan", PASSWORD).status_code == 200


def test_remember_me_sets_14_days(account, login_post, client):
    login_post("ivan", PASSWORD, remember=True)
    assert client.session.get_expiry_age() == 14 * 24 * 3600


def test_without_remember_me_expires_at_browser_close(account, login_post, client):
    login_post("ivan", PASSWORD)
    assert client.session.get_expire_at_browser_close() is True


def test_logout_post(account, login_post, client):
    login_post("ivan", PASSWORD)
    response = client.post("/accounts/logout/")
    assert response.status_code == 302 and response.url == "/accounts/login/"
    assert "_auth_user_id" not in client.session


def test_staff_login_default_redirect_to_admin(db, django_user_model, login_post):
    django_user_model.objects.create_user("boss", password=PASSWORD, is_staff=True)
    assert login_post("boss", PASSWORD).url == "/admin/"


def test_owner_login_default_redirect_to_my_units(account, login_post):
    assert login_post("ivan", PASSWORD).url == "/my/"


def test_unsafe_next_ignored(account, client):
    response = client.post(
        "/accounts/login/", {"username": "ivan", "password": PASSWORD, "next": "//evil.example/x"}
    )
    assert response.url == "/my/"


def test_lockout_after_5_failures_same_user(account, login_post, client):
    for _ in range(5):
        login_post("ivan", "wrong")
    response = login_post("ivan", PASSWORD)
    assert response.status_code == 429
    assert "Твърде много неуспешни опита" in response.content.decode()
    assert "_auth_user_id" not in client.session


def test_lockout_per_ip_across_usernames(account, login_post):
    for index in range(5):
        login_post(f"nobody{index}", "wrong", ip="10.9.9.9")
    assert login_post("ivan", PASSWORD, ip="10.9.9.9").status_code == 429
    assert login_post("ivan", PASSWORD, ip="10.1.1.1").status_code == 302


def test_email_and_username_share_counter(account, login_post):
    for index in range(5):
        login_post("ivan" if index % 2 else "ivan@example.com", "wrong", ip=f"10.0.1.{index}")
    assert login_post("ivan", PASSWORD, ip="10.0.2.1").status_code == 429


def test_unlock_after_cooloff(account, login_post):
    from axes.models import AccessAttempt

    for _ in range(5):
        login_post("ivan", "wrong")
    assert login_post("ivan", PASSWORD).status_code == 429
    AccessAttempt.objects.update(attempt_time=timezone.now() - timedelta(minutes=16))
    assert login_post("ivan", PASSWORD).status_code == 302


def _request_with(forwarded):
    from django.test import RequestFactory

    return RequestFactory().get("/", REMOTE_ADDR="10.0.0.9", HTTP_X_FORWARDED_FOR=forwarded)


@override_settings(ACCOUNTS_TRUSTED_PROXY_COUNT=1)
def test_trusted_proxy_count_uses_forwarded_for():
    from apps.accounts.security import client_ip

    assert client_ip(_request_with("6.6.6.6, 203.0.113.7")) == "203.0.113.7"


def test_default_ignores_forwarded_for():
    from apps.accounts.security import client_ip

    assert client_ip(_request_with("203.0.113.7")) == "10.0.0.9"


def test_login_attempts_logged_without_password(account, login_post, caplog):
    with caplog.at_level(logging.INFO, logger="apps.accounts.auth"):
        login_post("ivan", "Wrong-Secret-999")
        login_post("ivan", PASSWORD)
    text = caplog.text
    assert "ivan" in text
    assert "Wrong-Secret-999" not in text and PASSWORD not in text


def test_password_change_requires_old_password_and_validators(account, client):
    client.force_login(account.user, backend="apps.accounts.backends.UsernameOrEmailBackend")
    url = "/accounts/password/"
    new = "Nova-Parola-987!"
    bad_old = client.post(url, {"old_password": "nope", "new_password1": new, "new_password2": new})
    assert bad_old.status_code == 200
    weak = client.post(
        url, {"old_password": PASSWORD, "new_password1": "12345678", "new_password2": "12345678"}
    )
    assert weak.status_code == 200
    ok = client.post(url, {"old_password": PASSWORD, "new_password1": new, "new_password2": new})
    assert ok.status_code == 302
    account.user.refresh_from_db()
    assert account.user.check_password("Nova-Parola-987!")
    assert OwnerAccount.objects.count() == 1
