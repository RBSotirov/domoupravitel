import logging

from django.urls import reverse
from django.utils import timezone
from django.utils.text import Truncator

logger = logging.getLogger(__name__)

# Only ids go to the log: no titles, texts, names or e-mail addresses.
# apps.notifications is imported inside the functions: community.services imports this module.


def announcement_published(announcement) -> int:
    logger.info(
        "announcement_published id=%s building=%s", announcement.pk, announcement.building_id
    )
    try:
        return _email_announcement(announcement.pk)
    except Exception:
        logger.exception("announcement email failed id=%s", announcement.pk)
        return 0


def _email_announcement(pk: int) -> int:
    from apps.notifications.config import absolute_url, public_url
    from apps.notifications.models import OutgoingEmail
    from apps.notifications.recipients import building_owner_accounts
    from apps.notifications.rendering import render_email
    from apps.notifications.services import EmailSpec, queue_emails

    from .models import Announcement

    now = timezone.now()
    announcement = Announcement.objects.visible(now).filter(pk=pk).first()
    if announcement is None:
        return 0
    if not public_url():
        logger.warning("announcement email not sent id=%s: no public url", pk)
        return 0
    key = f"announcement:{pk}"
    already = OutgoingEmail.objects.filter(
        kind=OutgoingEmail.Kind.ANNOUNCEMENT, dedupe_key=key, user__isnull=False
    ).values("user_id")
    accounts = building_owner_accounts(
        announcement.building, timezone.localdate(), pref="announcement"
    ).exclude(user_id__in=already)
    context = {
        "title": announcement.title,
        "excerpt": Truncator(announcement.body).chars(300),
        "url": absolute_url(reverse("community:announcement_detail", args=[pk])),
        "profile_url": absolute_url(reverse("accounts:profile")) + "#notifications",
    }
    rendered = render_email("announcement", context)
    specs = [
        EmailSpec(
            to=account.user.email,
            kind=OutgoingEmail.Kind.ANNOUNCEMENT,
            rendered=rendered,
            user=account.user,
            building=announcement.building,
            dedupe_key=key,
        )
        for account in accounts
    ]
    queue_emails(specs)
    return len(specs)


def issue_status_changed(issue, old: str, new: str) -> int:
    logger.info(
        "issue_status_changed id=%s building=%s %s->%s", issue.pk, issue.building_id, old, new
    )
    try:
        return _email_issue(issue.pk, new)
    except Exception:
        logger.exception("issue email failed id=%s", issue.pk)
        return 0


def _email_issue(pk: int, new: str) -> int:
    from apps.accounts.models import OwnerAccount
    from apps.notifications.config import absolute_url, public_url
    from apps.notifications.models import OutgoingEmail
    from apps.notifications.rendering import render_email
    from apps.notifications.services import EmailSpec, queue_email

    from .models import Issue

    issue = Issue.objects.select_related("submitted_by").filter(pk=pk).first()
    user = issue.submitted_by if issue else None
    if user is None or not user.is_active or user.is_staff or not user.email:
        return 0
    if not OwnerAccount.objects.filter(user=user, email_issues=True).exists():
        return 0
    if not public_url():
        logger.warning("issue email not sent id=%s: no public url", pk)
        return 0
    # An explicit context: staff_note and the status-change note never reach a template.
    rendered = render_email(
        "issue_status",
        {
            "title": issue.title,
            "status": Issue.Status(new).label,
            "public_reply": issue.public_reply,
            "url": absolute_url(reverse("community:issue_detail", args=[pk])),
            "profile_url": absolute_url(reverse("accounts:profile")) + "#notifications",
        },
    )
    queue_email(
        EmailSpec(
            to=user.email,
            kind=OutgoingEmail.Kind.ISSUE,
            rendered=rendered,
            user=user,
            building=issue.building,
            unit=issue.unit,
        )
    )
    return 1
