"""Emails of the accounts app: one-time links, "forgot password", email-change notice.

Link emails store a masked text (``MASK`` instead of the link); the real link is passed only to
the in-process delivery. The raw token never reaches the DB, a log or an exception message.
"""

import logging
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import DatabaseError, transaction
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import salted_hmac

from apps.notifications.config import (
    absolute_url,
    public_url,
    require_link_sending,
    sending_available,
)
from apps.notifications.models import OutgoingEmail
from apps.notifications.rendering import render_email
from apps.notifications.services import MASK, EmailSpec, queue_email

from . import services
from .models import Invitation, OwnerAccount, PasswordResetRequest
from .tokens import hash_token

logger = logging.getLogger(__name__)

RESET_LIMIT_PER_HOUR = 3
THROTTLE_KEEP = timedelta(hours=24)

LINK_EMAIL_MESSAGES = {
    "no_email": "Лицето няма email.",
    "already_sent": "Линкът вече е изпратен по email. При неуспех генерирайте нов линк.",
    "link_unusable": "Линкът вече не е валиден — генерирайте нов.",
    "wrong_person": "Линкът е за друго лице.",
}

_TEMPLATES = {
    Invitation.Purpose.INVITE.value: (
        "invitation",
        OutgoingEmail.Kind.INVITE,
        "accounts:invite_token",
    ),
    Invitation.Purpose.PASSWORD_RESET.value: (
        "password_reset",
        OutgoingEmail.Kind.PASSWORD_RESET,
        "accounts:reset_token",
    ),
}


class LinkEmailError(Exception):
    def __init__(self, code: str):
        self.code = code
        self.message = LINK_EMAIL_MESSAGES[code]
        super().__init__(self.message)


def link_email_target(invitation: Invitation) -> str:
    if invitation.purpose == Invitation.Purpose.PASSWORD_RESET:
        return invitation.user.email if invitation.user_id else ""
    return invitation.email


def _queue_link(invitation: Invitation, raw_token: str, *, to: str, username: str = ""):
    template, kind, url_name = _TEMPLATES[invitation.purpose]
    context = {"expires_at": invitation.expires_at, "username": username}
    link = absolute_url(reverse(url_name, args=[raw_token]))
    return queue_email(
        EmailSpec(
            to=to,
            kind=kind,
            rendered=render_email(template, {**context, "link": MASK}),
            secret=render_email(template, {**context, "link": link}),
            user=invitation.user,
            dedupe_key=f"link:{invitation.pk}",
        )
    )


def send_link_email(raw_token: str, purpose: str, *, person_id: int, by) -> OutgoingEmail:
    require_link_sending()
    token_hash = hash_token(raw_token)
    with transaction.atomic():
        try:
            invitation = services._lock_usable(token_hash, purpose)
        except services.LinkError:
            raise LinkEmailError("link_unusable") from None
        if invitation.person_id != person_id:
            raise LinkEmailError("wrong_person")
        if purpose == Invitation.Purpose.PASSWORD_RESET:
            linked = OwnerAccount.objects.filter(
                person_id=invitation.person_id, user_id=invitation.user_id
            ).exists()
            if not linked:
                raise LinkEmailError("link_unusable")
        target = link_email_target(invitation)
        if not target:
            raise LinkEmailError("no_email")
        kind = _TEMPLATES[purpose][1]
        if OutgoingEmail.objects.filter(kind=kind, dedupe_key=f"link:{invitation.pk}").exists():
            raise LinkEmailError("already_sent")
        username = invitation.user.get_username() if invitation.user_id else ""
        row = _queue_link(invitation, raw_token, to=target, username=username)
    row.refresh_from_db()
    return row


def _throttle_key(value: str) -> str:
    return salted_hmac("accounts.reset-throttle", value).hexdigest()


def _throttled(keys: list[str], now) -> bool:
    # Insert first, then count: two racing requests can both be refused, never both allowed.
    PasswordResetRequest.objects.filter(created_at__lt=now - THROTTLE_KEEP).delete()
    PasswordResetRequest.objects.bulk_create(
        [PasswordResetRequest(key_hash=key, created_at=now) for key in keys]
    )
    since = now - timedelta(hours=1)
    return any(
        PasswordResetRequest.objects.filter(key_hash=key, created_at__gt=since).count()
        > RESET_LIMIT_PER_HOUR
        for key in keys
    )


def request_password_reset(identifier: str, ip: str) -> None:
    identifier = identifier.strip()
    if not identifier:
        return
    keys = [_throttle_key("ip:" + ip), _throttle_key("id:" + identifier.casefold())]
    if _throttled(keys, timezone.now()):
        logger.info("forgot_password throttled")
        return
    if not sending_available() or not public_url():
        logger.warning("forgot_password not sent: email sending is not configured")
        return
    users = get_user_model().objects.filter(
        Q(username__iexact=identifier) | Q(email__iexact=identifier),
        is_active=True,
        is_staff=False,
        is_superuser=False,
        owner_account__isnull=False,
    )
    for user in users:
        if not user.email:
            continue
        try:
            with transaction.atomic():
                account = OwnerAccount.objects.select_related("user").get(user=user)
                issued = services.create_password_reset(account, created_by=None)
                _queue_link(
                    issued.invitation,
                    issued.raw_token,
                    to=user.email,
                    username=user.get_username(),
                )
        except (services.LinkError, DatabaseError, OwnerAccount.DoesNotExist):
            logger.warning("forgot_password link failed user=%s", user.pk)


def change_email(user, new_email: str) -> None:
    with transaction.atomic():
        locked = get_user_model().objects.select_for_update().get(pk=user.pk)
        old = locked.email
        new = get_user_model().objects.normalize_email(new_email)
        if old.casefold() == new.casefold():
            raise ValueError("The new email equals the current one.")
        locked.email = new
        locked.save(update_fields=["email"])
        if old:
            queue_email(
                EmailSpec(
                    to=old,
                    kind=OutgoingEmail.Kind.ACCOUNT,
                    rendered=render_email("email_changed", {}),
                    user=locked,
                )
            )
    user.email = new
