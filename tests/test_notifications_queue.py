from io import StringIO

import pytest
from django.core import mail
from django.core.management import call_command
from django.db import transaction
from django.utils import timezone

from apps.notifications.config import DISABLED_BACKEND
from apps.notifications.models import OutgoingEmail
from apps.notifications.rendering import RenderedEmail, render_email
from apps.notifications.services import EmailSpec, deliver, queue_email, queue_emails

FAILING = "tests.email_backends.FailingBackend"
FAILING_OPEN = "tests.email_backends.FailingOpenBackend"


def make_spec(to="a@example.com", kind="account", secret=None, **kwargs):
    return EmailSpec(
        to=to,
        kind=kind,
        rendered=RenderedEmail("Тема", "Текст", ""),
        secret=secret,
        **kwargs,
    )


def test_queue_email_creates_pending_row(db):
    row = queue_email(make_spec(), send=False)
    row.refresh_from_db()
    assert row.status == "pending"
    assert row.attempts == 0
    assert mail.outbox == []


def test_sent_row_has_sent_at_and_attempt(db, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        row = queue_email(make_spec())
    row.refresh_from_db()
    assert (row.status, row.attempts, row.last_error) == ("sent", 1, "")
    assert row.sent_at is not None
    assert len(mail.outbox) == 1


def test_rolled_back_transaction_sends_nothing(db, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True) as callbacks:
        with pytest.raises(RuntimeError), transaction.atomic():
            queue_email(make_spec())
            raise RuntimeError
    assert callbacks == []
    assert mail.outbox == []


def test_smtp_error_marks_failed_without_raising(db, settings):
    settings.EMAIL_BACKEND = FAILING
    row = queue_email(make_spec(), send=False)
    result = deliver([row.pk])
    row.refresh_from_db()
    assert (row.status, row.attempts, result.failed) == ("failed", 1, 1)


def test_last_error_has_no_exception_text(db, settings):
    settings.EMAIL_BACKEND = FAILING
    row = queue_email(make_spec(), send=False)
    deliver([row.pk])
    row.refresh_from_db()
    assert row.last_error == "SMTPServerDisconnected"
    assert "secret-password" not in row.last_error


def test_connection_open_error_fails_batch_once(db, settings):
    settings.EMAIL_BACKEND = FAILING_OPEN
    rows = queue_emails([make_spec("a@example.com"), make_spec("b@example.com")], send=False)
    deliver([row.pk for row in rows])
    for row in rows:
        row.refresh_from_db()
        assert (row.status, row.attempts, row.last_error) == ("failed", 1, "OSError")


def test_disabled_backend_keeps_pending(db, settings):
    settings.EMAIL_BACKEND = DISABLED_BACKEND
    row = queue_email(make_spec(), send=False)
    result = deliver([row.pk])
    row.refresh_from_db()
    assert (row.status, row.attempts) == ("pending", 0)
    assert row.last_error == "SMTP не е настроен."
    assert result.not_configured == 1


def test_secret_row_with_disabled_backend_skipped(db, settings):
    settings.EMAIL_BACKEND = DISABLED_BACKEND
    secret = RenderedEmail("Тема", "https://app.example.com/x", "")
    row = queue_email(make_spec(kind="invite", secret=secret), send=False)
    deliver([row.pk], secrets={row.pk: secret})
    row.refresh_from_db()
    assert (row.status, row.attempts) == ("skipped", 0)


def test_secret_text_sent_but_not_stored(db, django_capture_on_commit_callbacks):
    secret = RenderedEmail("Тема", "https://app.example.com/tok123", "")
    with django_capture_on_commit_callbacks(execute=True):
        row = queue_email(make_spec(kind="invite", secret=secret))
    row.refresh_from_db()
    assert "tok123" in mail.outbox[0].body
    assert "tok123" not in row.body
    assert row.has_secret


def test_retry_command_sends_failed(db, settings):
    row = queue_email(make_spec(), send=False)
    OutgoingEmail.objects.filter(pk=row.pk).update(status="failed", attempts=1)
    out = StringIO()
    call_command("send_pending_emails", stdout=out)
    row.refresh_from_db()
    assert row.status == "sent"
    assert "Изпратени: 1" in out.getvalue()


def test_retry_stops_after_five_attempts(db):
    row = queue_email(make_spec(), send=False)
    OutgoingEmail.objects.filter(pk=row.pk).update(status="failed", attempts=5)
    call_command("send_pending_emails", stdout=StringIO())
    row.refresh_from_db()
    assert (row.status, row.attempts) == ("failed", 5)
    assert mail.outbox == []


def test_retry_skips_secret_rows(db):
    secret = RenderedEmail("Тема", "x", "")
    row = queue_email(make_spec(kind="invite", secret=secret), send=False)
    call_command("send_pending_emails", stdout=StringIO())
    row.refresh_from_db()
    assert row.status == "pending"
    assert mail.outbox == []


def test_secret_row_without_in_process_secret_fails_without_attempt(db):
    secret = RenderedEmail("Тема", "x", "")
    row = queue_email(make_spec(kind="invite", secret=secret), send=False)
    deliver([row.pk])
    row.refresh_from_db()
    assert (row.status, row.attempts) == ("failed", 0)
    assert mail.outbox == []


def test_retry_skips_after_unsubscribe_or_email_change(
    make_person, make_owner_account, django_capture_on_commit_callbacks
):
    account = make_owner_account(make_person())
    row = queue_email(
        make_spec(to=account.user.email, kind="statement", user=account.user), send=False
    )
    account.email_statements = False
    account.save()
    deliver([row.pk])
    row.refresh_from_db()
    assert row.status == "skipped"
    assert mail.outbox == []


def test_send_pending_reports_not_configured(db, settings):
    settings.EMAIL_BACKEND = DISABLED_BACKEND
    queue_email(make_spec(), send=False)
    out = StringIO()
    call_command("send_pending_emails", stdout=out)
    assert "SMTP не е настроен — нищо не е изпратено (чакащи: 1)." in out.getvalue()


def test_claimed_row_not_sent_twice(db):
    row = queue_email(make_spec(), send=False)
    OutgoingEmail.objects.filter(pk=row.pk).update(claimed_at=timezone.now())
    deliver([row.pk])
    row.refresh_from_db()
    assert row.status == "pending"
    assert mail.outbox == []


def test_subject_single_line():
    rendered = render_email(
        "announcement",
        {"title": "Тема\nBcc: evil@example.com", "excerpt": "", "url": "", "profile_url": ""},
    )
    assert "\n" not in rendered.subject


def test_plain_text_not_html_escaped():
    rendered = render_email(
        "announcement",
        {"title": "Ремонт & боя", "excerpt": "A < B", "url": "", "profile_url": ""},
    )
    assert "Ремонт & боя" in rendered.body
    assert "&amp;" not in rendered.body


def test_queue_rejects_multiple_addresses(db):
    for bad in ("a@example.com, b@example.com", "a@example.com\nb@example.com"):
        with pytest.raises(ValueError):
            queue_email(make_spec(to=bad), send=False)
