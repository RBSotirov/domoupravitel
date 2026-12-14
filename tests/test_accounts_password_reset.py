from datetime import timedelta

import pytest

from apps.accounts import services
from apps.accounts.tokens import hash_token

NEW = "Nova-Parola-987!"


@pytest.fixture
def account(make_person, make_owner_account):
    return make_owner_account(make_person(), username="ivan")


@pytest.fixture
def issued(account, set_now):
    set_now()
    return services.create_password_reset(account, created_by=None)


def submit(client, issued, password=NEW):
    client.get(f"/accounts/reset/{issued.raw_token}/")
    return client.post("/accounts/reset/", {"new_password1": password, "new_password2": password})


def test_reset_link_sets_password_once(client, issued, account):
    response = submit(client, issued)
    assert response.status_code == 302 and response.url == "/accounts/login/"
    account.user.refresh_from_db()
    assert account.user.check_password(NEW)


def test_second_use_rejected_password_unchanged(client, issued, account):
    submit(client, issued)
    with pytest.raises(services.LinkError) as exc:
        services.complete_password_reset(hash_token(issued.raw_token), password="Other-Pass-555!")
    assert exc.value.code == "used"
    account.user.refresh_from_db()
    assert account.user.check_password(NEW)


def test_reset_link_expires_after_24h(client, issued, account, set_now):
    set_now(issued.invitation.created_at + timedelta(hours=25))
    with pytest.raises(services.LinkError) as exc:
        services.complete_password_reset(hash_token(issued.raw_token), password=NEW)
    assert exc.value.code == "expired"


def test_reset_invalidates_other_sessions(client, issued, account, django_user_model):
    from django.test import Client

    other = Client()
    other.force_login(account.user, backend="apps.accounts.backends.UsernameOrEmailBackend")
    assert other.get("/my/").status_code == 200
    submit(client, issued)
    assert other.get("/my/").status_code == 302


def test_reset_clears_lockout(client, issued, account, login_post):
    for _ in range(5):
        login_post("ivan", "wrong")
    assert login_post("ivan", "Test-Parola-123!").status_code == 429
    submit(client, issued)
    assert login_post("ivan", NEW).status_code == 302


def test_reset_link_dead_after_account_relinked(issued, account, django_user_model):
    other = django_user_model.objects.create_user("other", password="x")
    account.user = other
    account.save()
    with pytest.raises(services.LinkError) as exc:
        services.complete_password_reset(hash_token(issued.raw_token), password=NEW)
    assert exc.value.code == "revoked"
    old = django_user_model.objects.get(username="ivan")
    assert not old.check_password(NEW)
