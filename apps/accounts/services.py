from dataclasses import dataclass
from datetime import timedelta

from axes.utils import reset as reset_lockouts
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import DatabaseError, transaction
from django.utils import timezone

from apps.registry.models import Person

from .models import Invitation, OwnerAccount
from .tokens import generate_token, hash_token

LINK_MESSAGES = {
    "unknown": "Линкът е невалиден.",
    "expired": "Линкът е изтекъл. Поискайте нов от домоуправителя.",
    "revoked": "Линкът е отменен. Поискайте нов от домоуправителя.",
    "used": "Линкът вече е използван.",
    "has_account": "Лицето вече има акаунт. Използвайте „Линк за нова парола“.",
    "no_account": "Лицето няма акаунт. Създайте покана.",
    "username_taken": "Потребителското име е заето.",
}


class LinkError(Exception):
    def __init__(self, code: str):
        self.code = code
        self.message = LINK_MESSAGES[code]
        super().__init__(self.message)


@dataclass(frozen=True)
class IssuedLink:
    invitation: Invitation
    raw_token: str


def _revoke_active(person_id: int, purpose: str, now, user=None) -> None:
    active = Invitation.objects.filter(
        person_id=person_id,
        purpose=purpose,
        used_at__isnull=True,
        revoked_at__isnull=True,
        expires_at__gt=now,
    )
    if user is not None:
        active = active.filter(user=user)
    active.update(revoked_at=now)


def _issue(person, purpose, expires_at, created_by, email="", user=None) -> IssuedLink:
    raw = generate_token()
    invitation = Invitation.objects.create(
        purpose=purpose,
        person=person,
        user=user,
        email=email,
        token_hash=hash_token(raw),
        expires_at=expires_at,
        created_by=created_by,
    )
    return IssuedLink(invitation, raw)


@transaction.atomic
def create_invitation(person, *, created_by, email: str = "") -> IssuedLink:
    person = Person.objects.select_for_update().get(pk=person.pk)
    if OwnerAccount.objects.filter(person=person).exists():
        raise LinkError("has_account")
    now = timezone.now()
    _revoke_active(person.pk, Invitation.Purpose.INVITE, now)
    expires_at = now + timedelta(days=settings.ACCOUNTS_INVITATION_TTL_DAYS)
    return _issue(
        person,
        Invitation.Purpose.INVITE,
        expires_at,
        created_by,
        email=email or person.email,
    )


@transaction.atomic
def create_password_reset(account: OwnerAccount, *, created_by) -> IssuedLink:
    person = Person.objects.select_for_update().get(pk=account.person_id)
    account = OwnerAccount.objects.select_related("user").filter(person=person).first()
    if account is None:
        raise LinkError("no_account")
    now = timezone.now()
    _revoke_active(person.pk, Invitation.Purpose.PASSWORD_RESET, now, user=account.user)
    expires_at = now + timedelta(hours=settings.ACCOUNTS_PASSWORD_RESET_TTL_HOURS)
    return _issue(
        person,
        Invitation.Purpose.PASSWORD_RESET,
        expires_at,
        created_by,
        email=account.user.email,
        user=account.user,
    )


def link_status(token_hash: str, purpose: str) -> tuple[str, Invitation | None]:
    invitation = (
        Invitation.objects.select_related("user")
        .filter(token_hash=token_hash or "", purpose=purpose)
        .first()
    )
    if invitation is None:
        return "unknown", None
    return invitation.state(), invitation


def _lock_usable(token_hash: str, purpose: str) -> Invitation:
    """Person first, then the invitation; the state is re-checked on the locked row."""
    unlocked = Invitation.objects.filter(token_hash=token_hash or "", purpose=purpose).first()
    if unlocked is None:
        raise LinkError("unknown")
    Person.objects.select_for_update().get(pk=unlocked.person_id)
    invitation = (
        Invitation.objects.select_for_update().select_related("user").filter(pk=unlocked.pk).first()
    )
    if invitation is None:
        raise LinkError("unknown")
    state = invitation.state()
    if state != "active":
        raise LinkError(state)
    return invitation


@transaction.atomic
def accept_invitation(token_hash: str, *, username: str, password: str):
    invitation = _lock_usable(token_hash, Invitation.Purpose.INVITE)
    if OwnerAccount.objects.filter(person_id=invitation.person_id).exists():
        raise LinkError("has_account")
    User = get_user_model()
    if User.objects.filter(username__iexact=username).exists():
        raise LinkError("username_taken")
    try:
        with transaction.atomic():
            user = User.objects.create_user(username, email=invitation.email, password=password)
            OwnerAccount.objects.create(user=user, person_id=invitation.person_id)
    except DatabaseError:
        if OwnerAccount.objects.filter(person_id=invitation.person_id).exists():
            raise LinkError("has_account") from None
        raise LinkError("username_taken") from None
    invitation.used_at = timezone.now()
    invitation.save(update_fields=["used_at"])
    return user


@transaction.atomic
def complete_password_reset(token_hash: str, *, password: str):
    invitation = _lock_usable(token_hash, Invitation.Purpose.PASSWORD_RESET)
    if not OwnerAccount.objects.filter(
        person_id=invitation.person_id, user_id=invitation.user_id
    ).exists():
        raise LinkError("revoked")
    user = invitation.user
    user.set_password(password)
    user.save(update_fields=["password"])
    invitation.used_at = timezone.now()
    invitation.save(update_fields=["used_at"])
    reset_lockouts(username=user.get_username())
    return user


@transaction.atomic
def revoke(invitation: Invitation, *, by) -> bool:
    Person.objects.select_for_update().filter(pk=invitation.person_id).first()
    locked = Invitation.objects.select_for_update().filter(pk=invitation.pk).first()
    if locked is None or not locked.is_usable():
        return False
    locked.revoked_at = timezone.now()
    locked.save(update_fields=["revoked_at"])
    return True
