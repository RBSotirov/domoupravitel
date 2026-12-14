import re

import pytest
from django.contrib.auth.models import Permission
from django.urls import reverse

from apps.accounts import services
from apps.accounts.models import Invitation
from apps.accounts.tokens import hash_token

LIST = "admin:registry_person_changelist"


@pytest.fixture
def person(make_person):
    return make_person(email="ivan@example.com")


def run(client, action, *persons):
    return client.post(
        reverse(LIST),
        {"action": action, "_selected_action": [p.pk for p in persons]},
    )


def test_create_invitation_action_shows_link_qr_copy_once(admin_client, person):
    response = run(admin_client, "create_invitation_action", person)
    assert response.status_code == 200
    content = response.content.decode()
    match = re.search(r"http://testserver/accounts/invite/([\w-]+)/", content)
    assert match and "<svg" in content and "Копирай" in content
    assert "no-store" in response["Cache-Control"]
    invitation = Invitation.objects.get(person=person)
    assert invitation.token_hash == hash_token(match.group(1))
    listing = admin_client.get(reverse(LIST)).content.decode()
    assert match.group(1) not in listing


def test_action_requires_exactly_one_person(admin_client, make_person):
    response = run(admin_client, "create_invitation_action", make_person(), make_person())
    assert response.status_code == 302
    assert not Invitation.objects.exists()
    assert "Изберете точно едно лице." in admin_client.get(reverse(LIST)).content.decode()


def test_invite_person_with_account_refused(admin_client, person, make_owner_account):
    make_owner_account(person)
    run(admin_client, "create_invitation_action", person)
    assert not Invitation.objects.exists()
    page = admin_client.get(reverse(LIST)).content.decode()
    assert "Лицето вече има акаунт." in page


def test_reset_action_for_person_without_account_refused(admin_client, person):
    run(admin_client, "create_password_reset_action", person)
    assert not Invitation.objects.exists()
    assert "Лицето няма акаунт." in admin_client.get(reverse(LIST)).content.decode()


def test_reset_action_creates_link(admin_client, person, make_owner_account):
    make_owner_account(person)
    response = run(admin_client, "create_password_reset_action", person)
    assert "/accounts/reset/" in response.content.decode()
    assert Invitation.objects.get().purpose == Invitation.Purpose.PASSWORD_RESET


def test_reset_action_account_deleted_meanwhile_shows_message(
    admin_client, person, make_owner_account, monkeypatch
):
    account = make_owner_account(person)
    real = services.create_password_reset

    def stale(stale_account, **kwargs):
        account.delete()
        return real(stale_account, **kwargs)

    monkeypatch.setattr(services, "create_password_reset", stale)
    response = run(admin_client, "create_password_reset_action", person)
    assert response.status_code == 302
    assert not Invitation.objects.exists()
    assert "Лицето няма акаунт." in admin_client.get(reverse(LIST)).content.decode()


def test_invitation_admin_has_no_token_hash_and_no_add(admin_client, person):
    run(admin_client, "create_invitation_action", person)
    invitation = Invitation.objects.get()
    assert admin_client.get(reverse("admin:accounts_invitation_add")).status_code == 403
    detail = admin_client.get(reverse("admin:accounts_invitation_change", args=[invitation.pk]))
    assert detail.status_code == 200
    assert invitation.token_hash not in detail.content.decode()
    assert (
        invitation.token_hash
        not in admin_client.get(reverse("admin:accounts_invitation_changelist")).content.decode()
    )


def test_revoke_action(admin_client, person):
    run(admin_client, "create_invitation_action", person)
    invitation = Invitation.objects.get()
    admin_client.post(
        reverse("admin:accounts_invitation_changelist"),
        {"action": "revoke_action", "_selected_action": [invitation.pk]},
    )
    invitation.refresh_from_db()
    assert invitation.state() == "revoked"


def test_action_forbidden_without_add_invitation_permission(
    client, person, django_user_model, otp_login
):
    user = django_user_model.objects.create_user("viewer", password="x", is_staff=True)
    user.user_permissions.add(
        *Permission.objects.filter(codename__in=["view_person", "change_person"])
    )
    otp_login(client, user)
    response = run(client, "create_invitation_action", person)
    assert not Invitation.objects.exists()
    # Django admin ignores an action the user may not run and re-shows the list (200).
    assert response.status_code in (200, 302, 403)


def test_person_admin_still_has_registry_features(admin_client, person):
    response = admin_client.get(reverse(LIST) + "?q=ivan@example.com")
    assert response.status_code == 200 and "ivan@example.com" in response.content.decode()
    change = admin_client.get(reverse("admin:registry_person_change", args=[person.pk]))
    assert change.status_code == 200
    assert "заемания" in change.content.decode().lower()
