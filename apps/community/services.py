import hashlib
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import DatabaseError, transaction
from django.db.models import Sum
from django.urls import reverse
from django.utils import timezone

from apps.accounts.access import owned_buildings, owned_units
from apps.billing.models import (
    ALLOWED_METHODS,
    AmountMode,
    Charge,
    ChargeType,
    Frequency,
    Fund,
    Method,
    Period,
    Scope,
)
from apps.billing.services import PeriodClosedError, PreviewStaleError, generate_charges
from apps.expenses.models import Expense
from apps.registry.models import Building, Unit

from . import notifications
from .models import (
    Announcement,
    Issue,
    IssueStatusChange,
    Repair,
    RepairStatusChange,
)


class CommunityError(Exception):
    """The message is user-facing (Bulgarian)."""


class RepairAllocationError(CommunityError):
    pass


# --- Status history -------------------------------------------------------------------------


def save_repair(repair: Repair, *, user, note: str = "", created: bool) -> Repair:
    """Save a repair and write its status history; the old status is read under lock."""
    with transaction.atomic():
        stored = None
        if not created:
            stored = Repair.objects.select_for_update().get(pk=repair.pk)
        fund = Fund.objects.select_for_update().get(pk=repair.fund_id)
        if fund.building_id != repair.building_id:
            raise CommunityError("Фондът е от друга сграда.")
        if stored is not None:
            if stored.charge_type_id and (
                stored.building_id != repair.building_id or stored.fund_id != repair.fund_id
            ):
                raise CommunityError(
                    "Ремонтът вече е разпределен — сградата и фондът не се сменят."
                )
            # The admin form read the row before the lock: never overwrite a fresh allocation.
            repair.charge_type_id = stored.charge_type_id
        else:
            repair.created_by = user
        repair.save()
        if created:
            RepairStatusChange.objects.create(
                repair=repair, from_status="", to_status=repair.status, changed_by=user, note=note
            )
        elif stored.status != repair.status:
            RepairStatusChange.objects.create(
                repair=repair,
                from_status=stored.status,
                to_status=repair.status,
                changed_by=user,
                note=note,
            )
    return repair


def check_repair_expenses(repair: Repair) -> None:
    """Call after the M2M is saved: every linked expense must match building and fund."""
    expenses = (
        Expense.objects.select_for_update()
        .filter(pk__in=repair.expenses.values("pk"))
        .order_by("pk")
    )
    for expense in expenses:
        if expense.is_cancelled:
            raise CommunityError(f"Разход №{expense.pk} е анулиран.")
        if expense.building_id != repair.building_id or expense.fund_id != repair.fund_id:
            raise CommunityError(
                f"Разход №{expense.pk} е от друга сграда или друг фонд — не може да се свърже."
            )


def save_issue_status(issue: Issue, *, user, note: str = "") -> tuple[str, str] | None:
    with transaction.atomic():
        stored = Issue.objects.select_for_update().get(pk=issue.pk)
        old, new = stored.status, issue.status
        issue.save()
        if old == new:
            return None
        IssueStatusChange.objects.create(
            issue=issue, from_status=old, to_status=new, changed_by=user, note=note
        )
        transaction.on_commit(lambda: notifications.issue_status_changed(issue, old, new))
    return old, new


def submit_issue(*, user, unit, building, location, title, description, photo) -> Issue:
    with transaction.atomic():
        if unit is not None:
            if not owned_units(user).filter(pk=unit.pk).exists():
                raise CommunityError("Нямате право да подадете сигнал за този обект.")
            building = unit.entrance.building
        if building is None or not owned_buildings(user).filter(pk=building.pk).exists():
            raise CommunityError("Нямате право да подадете сигнал за този обект.")
        issue = Issue(
            building=building,
            unit=unit,
            location=location,
            title=title,
            description=description,
            photo=photo or "",
            status=Issue.Status.NEW,
            submitted_by=user,
        )
        issue.save()
        IssueStatusChange.objects.create(
            issue=issue, from_status="", to_status=Issue.Status.NEW, changed_by=user
        )
    return issue


def link_issue_to_repair(issue_id: int, repair: Repair) -> Issue:
    with transaction.atomic():
        issue = Issue.objects.select_for_update().get(pk=issue_id)
        if issue.repair_id is not None:
            raise CommunityError("Сигналът вече е свързан с ремонт.")
        if issue.building_id != repair.building_id:
            raise CommunityError("Сигналът е от друга сграда.")
        issue.repair = repair
        issue.save(update_fields=["repair", "updated_at"])
    return issue


def publish_announcements(queryset, *, now) -> tuple[int, int]:
    """Publish drafts; a draft whose expiry has passed is skipped, not an IntegrityError."""
    published = skipped = 0
    with transaction.atomic():
        drafts = (
            Announcement.objects.select_for_update()
            .filter(pk__in=list(queryset.values_list("pk", flat=True)), published_at__isnull=True)
            .order_by("pk")
        )
        for announcement in drafts:
            if announcement.expires_at is not None and announcement.expires_at <= now:
                skipped += 1
                continue
            announcement.published_at = now
            announcement.save(update_fields=["published_at", "updated_at"])
            published += 1
            transaction.on_commit(lambda a=announcement: notifications.announcement_published(a))
    return published, skipped


# --- Repair -> charge -----------------------------------------------------------------------


@dataclass(frozen=True)
class AllocationParams:
    amount: Decimal
    method: str
    scope: str
    entrance_id: int | None
    kinds: tuple[str, ...]
    min_floor: int | None
    unit_ids: tuple[int, ...]
    excluded_unit_ids: tuple[int, ...]
    exclusion_reason: str
    year: int
    month: int
    due_date: date


@dataclass(frozen=True)
class PreviewLine:
    unit_label: str
    unit_id: int
    amount: Decimal
    basis: str


@dataclass
class AllocationPreview:
    period: Period
    lines: list[PreviewLine]
    total: Decimal
    amount: Decimal
    rounding_diff: Decimal
    errors: list[str]
    warnings: list[str]
    fingerprint: str

    @property
    def ok(self) -> bool:
        return not self.errors and bool(self.lines)


@dataclass
class AllocationResult:
    charge_type: ChargeType
    created: int
    total: Decimal


def allocation_defaults(repair: Repair) -> dict:
    today = timezone.localdate()
    return {
        "amount": repair.actual_cost or repair.estimated_cost,
        "method": Method.EQUAL,
        "scope": Scope.ALL,
        "month": f"{today.year}-{today.month:02d}",
    }


def linked_expenses_summary(repair: Repair) -> dict:
    total = repair.linked_expenses_total
    return {
        "total": total,
        "estimated": repair.estimated_cost,
        "remaining": repair.estimated_cost - total,
    }


def check_allocatable(repair: Repair) -> None:
    if repair.charge_type_id is not None:
        raise RepairAllocationError("Ремонтът вече е разпределен като задължение.")
    if repair.status in (Repair.Status.PROPOSED, Repair.Status.CANCELLED):
        raise RepairAllocationError("Разпределя се само одобрен, текущ или завършен ремонт.")


def _validate_params(repair: Repair, params: AllocationParams) -> None:
    if params.amount is None or params.amount <= 0:
        raise RepairAllocationError("Сумата трябва да е по-голяма от 0.")
    if params.method not in ALLOWED_METHODS[AmountMode.TOTAL]:
        raise RepairAllocationError("Методът не е допустим за обща сума.")
    if params.scope not in Scope.values:
        raise RepairAllocationError("Невалиден обхват.")
    if not (2000 <= params.year <= 2100 and 1 <= params.month <= 12):
        raise RepairAllocationError("Невалиден месец.")
    if params.due_date < date(params.year, params.month, 1):
        raise RepairAllocationError("Падежът не може да е преди първо число на месеца.")
    building_id = repair.building_id
    for ids in (params.unit_ids, params.excluded_unit_ids):
        found = Unit.objects.filter(pk__in=ids, entrance__building_id=building_id).count()
        if found != len(set(ids)):
            raise RepairAllocationError("Има обект, който не е от сградата на ремонта.")
    if params.scope == Scope.MANUAL and not params.unit_ids:
        raise RepairAllocationError("Изберете поне един обект.")
    if params.scope != Scope.MANUAL and params.unit_ids:
        raise RepairAllocationError("Избраните обекти важат само при обхват „Избрани обекти“.")
    if params.scope != Scope.FILTER and (
        params.entrance_id or params.kinds or params.min_floor is not None
    ):
        raise RepairAllocationError("Входът, видовете и етажът важат само при обхват „По условие“.")
    if (
        params.entrance_id is not None
        and not repair.building.entrances.filter(pk=params.entrance_id).exists()
    ):
        raise RepairAllocationError("Входът е от друга сграда.")
    if params.excluded_unit_ids and not params.exclusion_reason.strip():
        raise RepairAllocationError("Посочете причина за изключването.")


def _build_charge_type(repair: Repair, params: AllocationParams) -> ChargeType:
    link = reverse("admin:community_repair_change", args=[repair.pk])
    return ChargeType(
        building=repair.building,
        name=f"Ремонт: {repair.title}"[:200],
        fund=repair.fund,
        is_active=True,
        frequency=Frequency.ONCE,
        amount_mode=AmountMode.TOTAL,
        method=params.method,
        amount=params.amount,
        scope=params.scope,
        entrance_id=params.entrance_id,
        kinds=list(params.kinds),
        min_floor=params.min_floor,
        exclusion_reason=params.exclusion_reason.strip(),
        valid_from=date(params.year, params.month, 1),
        due_date=params.due_date,
        due_day=None,
        note=f"Ремонт №{repair.pk}: {link}",
    )


def _create_charge_type(repair: Repair, params: AllocationParams) -> ChargeType:
    ct = _build_charge_type(repair, params)
    try:
        ct.full_clean()
    except ValidationError as exc:
        raise RepairAllocationError("; ".join(exc.messages)) from exc
    ct.save()
    ct.units.set(params.unit_ids)
    ct.excluded_units.set(params.excluded_unit_ids)
    return ct


def _fingerprint(repair, params, own, errors) -> str:
    digest = hashlib.sha256()
    parts = [
        repair.pk,
        f"{params.year}-{params.month:02d}",
        str(params.amount),
        params.method,
        params.scope,
        params.entrance_id,
        params.kinds,
        params.min_floor,
        params.unit_ids,
        params.excluded_unit_ids,
        params.exclusion_reason,
        params.due_date.isoformat(),
        sorted((ln.unit.pk, str(ln.amount)) for ln in own),
        sorted(errors),
    ]
    digest.update(repr(parts).encode())
    return digest.hexdigest()


def _build_preview(result, ct: ChargeType, repair: Repair, params: AllocationParams):
    own = [ln for ln in result.lines if ln.charge_type.pk == ct.pk]
    foreign_new = [ln for ln in result.lines if ln.charge_type.pk != ct.pk and ln.status == "new"]
    errors = list(result.errors)
    if foreign_new:
        errors.append(
            f"Първо начислете редовните задължения за месец {params.month:02d}.{params.year} "
            "(Начисляване), после разпределете ремонта."
        )
    warnings = [f"Обект {ln.unit} получава 0,00 €." for ln in own if ln.amount == Decimal("0.00")]
    lines = [PreviewLine(str(ln.unit), ln.unit.pk, ln.amount, ln.basis) for ln in own]
    total = sum((ln.amount for ln in own), Decimal("0.00"))
    return AllocationPreview(
        period=Period(year=params.year, month=params.month),
        lines=lines,
        total=total,
        amount=params.amount,
        rounding_diff=params.amount - total,
        errors=errors,
        warnings=warnings,
        fingerprint=_fingerprint(repair, params, own, result.errors),
    )


def preview_repair_allocation(repair: Repair, params: AllocationParams) -> AllocationPreview:
    """Compute the allocation inside a savepoint that is always rolled back."""
    check_allocatable(repair)
    _validate_params(repair, params)
    with transaction.atomic():
        ct = _create_charge_type(repair, params)
        result = generate_charges(
            repair.building, Period(year=params.year, month=params.month), dry_run=True
        )
        preview = _build_preview(result, ct, repair, params)
        transaction.set_rollback(True)
    return preview


def confirm_repair_allocation(
    repair_id: int, params: AllocationParams, *, user, expected_fingerprint: str
) -> AllocationResult:
    try:
        with transaction.atomic():
            repair = Repair.objects.filter(pk=repair_id).first()
            if repair is None:
                raise RepairAllocationError("Ремонтът не съществува.")
            # Order: Building -> Period -> Repair -> Fund -> ChargeType.
            building = Building.objects.select_for_update().get(pk=repair.building_id)
            period, _ = Period.objects.get_or_create(year=params.year, month=params.month)
            period = Period.objects.select_for_update().get(pk=period.pk)
            if period.is_closed:
                raise PeriodClosedError(period)
            repair = (
                Repair.objects.select_for_update()
                .select_related("building")
                .filter(pk=repair_id)
                .first()
            )
            if repair is None:
                raise RepairAllocationError("Ремонтът не съществува.")
            check_allocatable(repair)
            _validate_params(repair, params)
            ct = _create_charge_type(repair, params)
            dry = generate_charges(building, period, dry_run=True)
            preview = _build_preview(dry, ct, repair, params)
            if not preview.lines:
                raise RepairAllocationError("Няма задължения за разпределяне.")
            if preview.errors:
                raise RepairAllocationError("; ".join(preview.errors))
            if preview.fingerprint != expected_fingerprint:
                raise PreviewStaleError()
            generated = generate_charges(
                building, period, dry_run=False, expected_fingerprint=dry.fingerprint
            )
            if any(ln.charge_type.pk != ct.pk for ln in generated.new_lines):
                raise RepairAllocationError(
                    "Неочаквано начисление за друг вид — нищо не е записано."
                )
            charged = Charge.objects.filter(charge_type=ct).aggregate(total=Sum("amount"))["total"]
            if charged is not None:
                charged = charged.quantize(Decimal("0.01"))
            if charged != params.amount:
                raise RepairAllocationError(
                    "Сборът на задълженията не съвпада — нищо не е записано."
                )
            repair.charge_type = ct
            repair.save(update_fields=["charge_type", "updated_at"])
    except DatabaseError as exc:
        raise RepairAllocationError("Неуспешен запис, нищо не е записано.") from exc
    return AllocationResult(charge_type=ct, created=generated.created, total=charged)
