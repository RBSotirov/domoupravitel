import logging

logger = logging.getLogger(__name__)

# Only ids go to the log: no titles, texts, names or e-mail addresses.


def announcement_published(announcement) -> None:
    # TODO: T8 email
    logger.info(
        "announcement_published id=%s building=%s", announcement.pk, announcement.building_id
    )


def issue_status_changed(issue, old: str, new: str) -> None:
    # TODO: T8 email
    logger.info(
        "issue_status_changed id=%s building=%s %s->%s", issue.pk, issue.building_id, old, new
    )
