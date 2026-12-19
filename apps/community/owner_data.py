"""Read-only adapters for the owner pages.

They copy only what an owner may see: no User or Person objects, no ``staff_note``,
``created_by``, ``contractor``, ``decision_note`` or status-change notes.
"""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from .models import Announcement, Issue, Repair

CREATED_LABEL = "Създаден"
COMMON_PART = "Обща част"


@dataclass(frozen=True)
class OwnerAnnouncement:
    id: int
    building_name: str
    title: str
    body: str
    is_pinned: bool
    published_at: datetime
    expires_at: datetime | None
    has_attachment: bool
    attachment_is_image: bool


@dataclass(frozen=True)
class OwnerStatusEntry:
    changed_at: datetime
    from_label: str
    to_label: str


@dataclass(frozen=True)
class OwnerRepair:
    id: int
    building_name: str
    title: str
    description: str
    status: str
    status_label: str
    estimated_cost: Decimal
    actual_cost: Decimal | None
    fund_name: str
    decision_date: date | None
    started_on: date | None
    finished_on: date | None
    history: tuple[OwnerStatusEntry, ...]


@dataclass(frozen=True)
class OwnerIssue:
    id: int
    building_name: str
    unit_label: str
    location: str
    title: str
    description: str
    status: str
    status_label: str
    public_reply: str
    created_at: datetime
    has_photo: bool
    repair: tuple[int, str] | None
    history: tuple[OwnerStatusEntry, ...]


def _history(changes, choices) -> tuple[OwnerStatusEntry, ...]:
    labels = dict(choices.choices)
    return tuple(
        OwnerStatusEntry(
            changed_at=change.changed_at,
            from_label=labels.get(change.from_status, change.from_status) or CREATED_LABEL,
            to_label=labels.get(change.to_status, change.to_status),
        )
        for change in changes.all()
    )


def owner_announcement(announcement: Announcement) -> OwnerAnnouncement:
    name = announcement.attachment.name.lower() if announcement.attachment else ""
    return OwnerAnnouncement(
        id=announcement.pk,
        building_name=announcement.building.name,
        title=announcement.title,
        body=announcement.body,
        is_pinned=announcement.is_pinned,
        published_at=announcement.published_at,
        expires_at=announcement.expires_at,
        has_attachment=bool(name),
        attachment_is_image=name.endswith((".jpg", ".jpeg", ".png")),
    )


def owner_repair(repair: Repair) -> OwnerRepair:
    return OwnerRepair(
        id=repair.pk,
        building_name=repair.building.name,
        title=repair.title,
        description=repair.description,
        status=repair.status,
        status_label=repair.get_status_display(),
        estimated_cost=repair.estimated_cost,
        actual_cost=repair.actual_cost,
        fund_name=repair.fund.name,
        decision_date=repair.decision_date,
        started_on=repair.started_on,
        finished_on=repair.finished_on,
        history=_history(repair.status_changes, Repair.Status),
    )


def owner_issue(issue: Issue) -> OwnerIssue:
    repair = issue.repair
    return OwnerIssue(
        id=issue.pk,
        building_name=issue.building.name,
        unit_label=str(issue.unit) if issue.unit_id else COMMON_PART,
        location=issue.location,
        title=issue.title,
        description=issue.description,
        status=issue.status,
        status_label=issue.get_status_display(),
        public_reply=issue.public_reply,
        created_at=issue.created_at,
        has_photo=bool(issue.photo),
        repair=(repair.pk, repair.title) if repair is not None and repair.is_public else None,
        history=_history(issue.status_changes, Issue.Status),
    )
