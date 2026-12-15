"""The outgoing-email queue.

Rows are written first and sent after commit. A row with ``has_secret`` stores a masked text; the
real text (with the one-time link) exists only in the ``secrets`` argument of the process that
queued it, so a retry can never send it. Logs carry ids, kinds and statuses only.
"""

import logging
from dataclasses import dataclass
from datetime import timedelta
from functools import partial
from smtplib import SMTPException

from django.conf import settings
from django.core.mail import EmailMultiAlternatives, get_connection
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .backends import EmailNotConfigured
from .config import sending_available
from .models import OutgoingEmail
from .rendering import RenderedEmail

logger = logging.getLogger(__name__)

MASK = "[линкът е скрит]"
CLAIM_TTL = timedelta(minutes=15)
CHECKED_KINDS = (
    OutgoingEmail.Kind.ANNOUNCEMENT,
    OutgoingEmail.Kind.ISSUE,
    OutgoingEmail.Kind.STATEMENT,
)

ERR_UNSUBSCRIBED = "Получателят се е отписал или е сменил email-а."
ERR_SECRET_RETRY = "Писмо с еднократен линк не се изпраща повторно — генерирайте нов линк."
ERR_NOT_CONFIGURED = "SMTP не е настроен."
ERR_SECRET_NOT_CONFIGURED = "SMTP не е настроен — линкът не е изпратен; генерирайте нов."


@dataclass(frozen=True)
class EmailSpec:
    to: str
    kind: str
    rendered: RenderedEmail  # what is STORED
    secret: RenderedEmail | None = None  # what is SENT when the stored text is masked
    user: object = None
    building: object = None
    unit: object = None
    dedupe_key: str = ""


@dataclass
class DeliveryResult:
    sent: int = 0
    failed: int = 0
    skipped: int = 0
    not_configured: int = 0


def _check_address(address: str) -> None:
    if not address or any(char in address for char in ",;\r\n") or " " in address.strip():
        raise ValueError("A message needs exactly one recipient address.")


def queue_emails(specs: list[EmailSpec], *, send: bool = True) -> list[OutgoingEmail]:
    for spec in specs:
        _check_address(spec.to)
    rows = [
        OutgoingEmail.objects.create(
            to_email=spec.to,
            subject=spec.rendered.subject,
            body=spec.rendered.body,
            html_body=spec.rendered.html,
            kind=spec.kind,
            has_secret=spec.secret is not None,
            dedupe_key=spec.dedupe_key,
            user=spec.user,
            building=spec.building,
            unit=spec.unit,
        )
        for spec in specs
    ]
    if send and rows:
        pairs = zip(rows, specs, strict=True)
        secrets = {row.pk: spec.secret for row, spec in pairs if spec.secret}
        ids = [row.pk for row in rows]
        transaction.on_commit(partial(deliver, ids, secrets=secrets), robust=True)
    return rows


def queue_email(spec: EmailSpec, *, send: bool = True) -> OutgoingEmail:
    return queue_emails([spec], send=send)[0]


def _safe_error(exc: Exception) -> str:
    text = type(exc).__name__
    code = getattr(exc, "smtp_code", None)
    if code is not None:
        text += f" {code}"
    return text[:255]


def _claim(pk: int, now) -> bool:
    free = Q(claimed_at__isnull=True) | Q(claimed_at__lt=now - CLAIM_TTL)
    open_states = [OutgoingEmail.Status.PENDING, OutgoingEmail.Status.FAILED]
    rows = OutgoingEmail.objects.filter(pk=pk, status__in=open_states).filter(free)
    return rows.update(claimed_at=now) == 1


def _finish(row: OutgoingEmail, *, status=None, error=None, attempt=False, sent=False) -> None:
    fields = ["claimed_at"]
    row.claimed_at = None
    if status is not None:
        row.status = status
        fields.append("status")
    if error is not None:
        row.last_error = error
        fields.append("last_error")
    if attempt:
        row.attempts += 1
        fields.append("attempts")
    if sent:
        row.sent_at = timezone.now()
        fields.append("sent_at")
    row.save(update_fields=fields)


def _message(row: OutgoingEmail, rendered: RenderedEmail | None, connection):
    subject = rendered.subject if rendered else row.subject
    body = rendered.body if rendered else row.body
    html = rendered.html if rendered else row.html_body
    message = EmailMultiAlternatives(
        subject, body, settings.DEFAULT_FROM_EMAIL, to=[row.to_email], connection=connection
    )
    if html:
        message.attach_alternative(html, "text/html")
    return message


def _claim_batch(ids, secrets, manual, result) -> list[OutgoingEmail]:
    from .recipients import still_wants

    todo = []
    open_states = (OutgoingEmail.Status.PENDING, OutgoingEmail.Status.FAILED)
    for row in OutgoingEmail.objects.filter(pk__in=ids).order_by("pk"):
        if row.status not in open_states:
            continue
        if not manual and row.attempts >= settings.NOTIFICATIONS_MAX_ATTEMPTS:
            continue
        if not _claim(row.pk, timezone.now()):
            continue
        if row.has_secret and row.pk not in secrets:
            _finish(row, status=OutgoingEmail.Status.FAILED, error=ERR_SECRET_RETRY)
            result.failed += 1
        elif row.kind in CHECKED_KINDS and not still_wants(row):
            _finish(row, status=OutgoingEmail.Status.SKIPPED, error=ERR_UNSUBSCRIBED)
            result.skipped += 1
        else:
            todo.append(row)
    return todo


def _send_batch(todo, secrets, result) -> None:
    connection = get_connection()
    try:
        connection.open()
    except (OSError, SMTPException) as exc:
        for row in todo:
            _finish(row, status=OutgoingEmail.Status.FAILED, error=_safe_error(exc), attempt=True)
            result.failed += 1
        return
    try:
        for row in todo:
            try:
                _message(row, secrets.get(row.pk), connection).send()
            except EmailNotConfigured:
                result.not_configured += 1
                if row.has_secret:
                    _finish(
                        row, status=OutgoingEmail.Status.SKIPPED, error=ERR_SECRET_NOT_CONFIGURED
                    )
                    result.skipped += 1
                else:
                    _finish(row, error=ERR_NOT_CONFIGURED)
            except Exception as exc:
                _finish(
                    row, status=OutgoingEmail.Status.FAILED, error=_safe_error(exc), attempt=True
                )
                result.failed += 1
            else:
                _finish(row, status=OutgoingEmail.Status.SENT, error="", attempt=True, sent=True)
                result.sent += 1
    finally:
        try:
            connection.close()
        except Exception:
            logger.warning("email connection close failed")


def deliver(
    ids: list[int],
    *,
    secrets: dict[int, RenderedEmail] | None = None,
    manual: bool = False,
) -> DeliveryResult:
    result = DeliveryResult()
    try:
        secrets = secrets or {}
        todo = _claim_batch(ids, secrets, manual, result)
        if todo:
            _send_batch(todo, secrets, result)
    except Exception:
        logger.exception("deliver failed ids=%s", ids)
    return result


def retry_pending() -> DeliveryResult:
    ids = list(
        OutgoingEmail.objects.filter(
            status__in=[OutgoingEmail.Status.PENDING, OutgoingEmail.Status.FAILED],
            has_secret=False,
            attempts__lt=settings.NOTIFICATIONS_MAX_ATTEMPTS,
        )
        .order_by("pk")
        .values_list("pk", flat=True)
    )
    if not ids:
        return DeliveryResult()
    if not sending_available():
        return DeliveryResult(not_configured=len(ids))
    return deliver(ids)
