import logging
from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.test import override_settings

from apps.accounts import services
from apps.accounts.models import Invitation, OwnerAccount
from apps.accounts.tokens import hash_token

PASSWORD = "Nova-Parola-987!"


@pytest.fixture
def person(make_person):
    return make_person(email="ivan@example.com")


@pytest.fixture
def issued(person, set_now):
    set_now()
    return services.create_invitation(person, created_by=None)


def open_link(client, issued):
    client.get(f"/accounts/invite/{issued.raw_token}/")
    return client.get("/accounts/invite/")


def accept(client, username="ivan-owner", password=PASSWORD):
    return client.post(
        "/accounts/invite/", {"username": username, "password1": password, "password2": password}
    )


def test_valid_invitation_creates_user_and_account(client, issued, person):
    assert open_link(client, issued).status_code == 200
    response = accept(client)
    assert response.status_code == 302 and response.url == "/accounts/login/"
    account = OwnerAccount.objects.get(person=person)
    assert account.user.username == "ivan-owner"
    assert account.user.check_password(PASSWORD)
    issued.invitation.refresh_from_db()
    assert issued.invitation.state() == "used"


def test_default_username_is_invitation_email(client, issued):
    assert 'value="ivan@example.com"' in open_link(client, issued).content.decode()


def test_expired_invitation_message(client, issued, set_now):
    set_now(issued.invitation.expires_at + timedelta(seconds=1))
    assert services.LINK_MESSAGES["expired"] in open_link(client, issued).content.decode()


def test_revoked_invitation_message(client, issued):
    assert services.revoke(issued.invitation, by=None) is True
    assert services.LINK_MESSAGES["revoked"] in open_link(client, issued).content.decode()


def test_used_invitation_message(client, issued):
    open_link(client, issued)
    accept(client)
    client.get(f"/accounts/invite/{issued.raw_token}/")
    assert services.LINK_MESSAGES["used"] in client.get("/accounts/invite/").content.decode()


def test_unknown_token_message(client, db):
    client.get("/accounts/invite/not-a-real-token/")
    assert services.LINK_MESSAGES["unknown"] in client.get("/accounts/invite/").content.decode()


def test_reuse_rejected_and_no_second_user(client, issued, django_user_model):
    open_link(client, issued)
    accept(client)
    users = django_user_model.objects.count()
    with pytest.raises(services.LinkError) as exc:
        services.accept_invitation(hash_token(issued.raw_token), username="x2", password=PASSWORD)
    assert exc.value.code == "used"
    assert django_user_model.objects.count() == users


def test_token_not_stored_in_plain(client, issued, caplog):
    with caplog.at_level(logging.DEBUG):
        open_link(client, issued)
        accept(client)
    raw = issued.raw_token
    for invitation in Invitation.objects.all():
        for field in invitation._meta.concrete_fields:
            assert raw not in str(getattr(invitation, field.attname) or "")
    assert raw not in str(dict(client.session))
    assert raw not in caplog.text


@pytest.mark.parametrize("method", ["get", "post", "put"])
def test_token_url_always_redirects_token_free(client, issued, method):
    for token in (issued.raw_token, "unknown-token"):
        response = getattr(client, method)(f"/accounts/invite/{token}/")
        assert response.status_code == 302 and response.url == "/accounts/invite/"
        assert response["Referrer-Policy"] == "no-referrer"
        assert token not in response.url


def test_token_url_for_expired_and_used_redirects(client, issued, set_now):
    set_now(issued.invitation.expires_at + timedelta(days=1))
    assert client.get(f"/accounts/invite/{issued.raw_token}/").status_code == 302


def test_link_revoked_between_get_and_post_is_rejected(client, issued, django_user_model):
    assert open_link(client, issued).status_code == 200
    services.revoke(issued.invitation, by=None)
    users = django_user_model.objects.count()
    response = accept(client)
    assert services.LINK_MESSAGES["revoked"] in response.content.decode()
    assert django_user_model.objects.count() == users


def test_username_taken_form_error_invitation_still_usable(client, issued, django_user_model):
    django_user_model.objects.create_user("Ivan-Owner", password="x")
    open_link(client, issued)
    response = accept(client)
    assert response.status_code == 200
    assert services.LINK_MESSAGES["username_taken"] in response.content.decode()
    issued.invitation.refresh_from_db()
    assert issued.invitation.state() == "active"
    assert not OwnerAccount.objects.exists()


def test_password_validators_enforced(client, issued):
    open_link(client, issued)
    response = accept(client, password="12345678")
    assert response.status_code == 200
    assert not OwnerAccount.objects.exists()


def test_new_invite_revokes_previous(person, issued):
    second = services.create_invitation(person, created_by=None)
    issued.invitation.refresh_from_db()
    assert issued.invitation.state() == "revoked"
    assert second.invitation.state() == "active"


def test_invite_person_with_account_refused(person, make_owner_account):
    make_owner_account(person)
    with pytest.raises(services.LinkError) as exc:
        services.create_invitation(person, created_by=None)
    assert exc.value.code == "has_account"
    assert not Invitation.objects.exists()


@override_settings(ACCOUNTS_INVITATION_TTL_DAYS=3)
def test_ttl_setting_respected(person, set_now):
    now = set_now()
    issued = services.create_invitation(person, created_by=None)
    assert issued.invitation.expires_at == now + timedelta(days=3)


def test_accept_then_login_sees_own_units(
    client, issued, person, make_unit, own, fixed_today, login_post
):
    unit = make_unit()
    own(unit, person)
    open_link(client, issued)
    accept(client)
    assert login_post("ivan-owner", PASSWORD).status_code == 302
    page = client.get("/my/")
    assert page.status_code == 200 and str(unit) in page.content.decode()
    assert get_user_model().objects.filter(username="ivan-owner").exists()
