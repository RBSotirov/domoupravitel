from datetime import timedelta

import pytest
from django.db import IntegrityError, transaction

from apps.accounts.models import Invitation, OwnerAccount
from apps.accounts.tokens import generate_token, hash_token


def test_hash_token_is_sha256_hex_and_differs_from_raw():
    raw = generate_token()
    hashed = hash_token(raw)
    assert len(hashed) == 64 and set(hashed) <= set("0123456789abcdef")
    assert hashed != raw
    assert hash_token(raw) == hashed
    assert len(raw) >= 43  # 32 random bytes, urlsafe


def make_invitation(person, now, **kwargs):
    defaults = {
        "purpose": Invitation.Purpose.INVITE,
        "person": person,
        "token_hash": hash_token(generate_token()),
        "expires_at": now + timedelta(days=1),
    }
    return Invitation.objects.create(**{**defaults, **kwargs})


def test_invitation_state_order_used_revoked_expired_active(db, make_person, set_now):
    now = set_now()
    person = make_person()
    assert make_invitation(person, now).state() == "active"
    assert make_invitation(person, now, expires_at=now).state() == "expired"
    assert make_invitation(person, now, revoked_at=now).state() == "revoked"
    assert make_invitation(person, now, used_at=now).state() == "used"
    # Expired and revoked: revoked wins over expired.
    old = make_invitation(person, now, expires_at=now - timedelta(days=1), revoked_at=now)
    assert old.state() == "revoked"
    assert old.is_usable() is False


def test_invitation_purpose_user_constraint(db, make_person, set_now, django_user_model):
    now = set_now()
    person = make_person()
    user = django_user_model.objects.create_user("u", password="x")
    with pytest.raises(IntegrityError), transaction.atomic():
        make_invitation(person, now, user=user)
    with pytest.raises(IntegrityError), transaction.atomic():
        make_invitation(person, now, purpose=Invitation.Purpose.PASSWORD_RESET)
    with pytest.raises(IntegrityError), transaction.atomic():
        make_invitation(person, now, used_at=now, revoked_at=now)


def test_owneraccount_person_unique(db, make_person, django_user_model):
    person = make_person()
    OwnerAccount.objects.create(
        user=django_user_model.objects.create_user("a", password="x"), person=person
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        OwnerAccount.objects.create(
            user=django_user_model.objects.create_user("b", password="x"), person=person
        )


def test_verbose_names_bulgarian():
    from django.apps import apps

    assert apps.get_app_config("accounts").verbose_name == "Акаунти"
    assert OwnerAccount._meta.verbose_name == "Акаунт на собственик"
    assert Invitation._meta.verbose_name == "Покана / линк"
