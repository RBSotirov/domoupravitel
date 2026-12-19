"""Column helpers for the admin lists: money, dates and coloured status labels.

They are model-agnostic and never query the database. Dates are formatted per column (not through
`DATE_FORMAT`), so the owner pages keep their own format.
"""

from collections import defaultdict
from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal

from django.utils import timezone
from django.utils.dateformat import format as format_date
from unfold.decorators import display

from apps.accounts.templatetags.accounts_money import eur

EMPTY = "—"

ISSUE_STATUS_COLORS = {"new": "danger", "in_progress": "warning", "resolved": "success"}
REPAIR_STATUS_COLORS = {
    "proposed": "info",
    "approved": "primary",
    "in_progress": "warning",
    "done": "success",
    "cancelled": "danger",
}
EMAIL_STATUS_COLORS = {
    "pending": "info",
    "sent": "success",
    "failed": "danger",
    "skipped": "warning",
}
INVITATION_STATE_COLORS = {
    "active": "success",
    "used": "info",
    "revoked": "danger",
    "expired": "warning",
}
# An empty colour is the neutral grey; an unlisted key would show the raw key instead of the text.
ANNOUNCEMENT_STATE_COLORS = {"draft": "info", "published": "success", "expired": ""}


def fmt_money(value: Decimal | None) -> str:
    """`eur()` is the project's money format; floatformat also fixes SQLite's unscaled sums."""
    if value is None:
        return EMPTY
    return eur(value)


def fmt_date(value: date | None) -> str:
    if value is None:
        return EMPTY
    return format_date(value, "d.m.Y")


def fmt_datetime(value: datetime | None) -> str:
    if value is None:
        return EMPTY
    return format_date(timezone.localtime(value), "d.m.Y H:i")


def _column(field: str, description: str, ordering: str | None, **options) -> Callable:
    def decorate(render: Callable) -> Callable:
        def column(obj):
            return render(getattr(obj, field))

        column.__name__ = field
        return display(description=description, ordering=ordering or field, **options)(column)

    return decorate


def money_column(field: str, description: str, *, ordering: str | None = None) -> Callable:
    return _column(field, description, ordering, formatting="price")(fmt_money)


def date_column(field: str, description: str, *, ordering: str | None = None) -> Callable:
    return _column(field, description, ordering)(fmt_date)


def datetime_column(field: str, description: str, *, ordering: str | None = None) -> Callable:
    return _column(field, description, ordering)(fmt_datetime)


def status_column(
    field: str, description: str, colors: dict[str, str], *, ordering: str | None = None
) -> Callable:
    """A coloured label with the choice's display text. Unlisted values stay grey."""

    def column(obj):
        return getattr(obj, field), getattr(obj, f"get_{field}_display")()

    column.__name__ = field
    return display(
        description=description,
        ordering=ordering or field,
        label=defaultdict(str, colors),
    )(column)


def bool_status_column(
    field: str,
    description: str,
    *,
    true: tuple[str, str],
    false: tuple[str, str],
    ordering: str | None = None,
) -> Callable:
    """`true` and `false` are (text, colour) pairs for a boolean field."""
    states = {True: ("true", *true), False: ("false", *false)}

    def column(obj):
        key, text, _color = states[bool(getattr(obj, field))]
        return key, text

    column.__name__ = field
    return display(
        description=description,
        ordering=ordering or field,
        label={key: color for key, _text, color in states.values()},
    )(column)
