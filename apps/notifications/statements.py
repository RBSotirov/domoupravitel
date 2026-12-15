"""Monthly per-account statements by email: one message per account, built from the same
balances as the owner pages (``payments.balances``), which are only read here."""

import calendar
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from apps.accounts.access import owned_units
from apps.accounts.models import OwnerAccount
from apps.billing.models import Charge
from apps.payments.balances import UnitBalance, unit_balance
from apps.payments.models import Payment
from apps.registry.models import Building

from .config import EmailConfigError, absolute_url, require_link_sending
from .models import OutgoingEmail
from .recipients import building_owner_accounts
from .rendering import render_email
from .services import EmailSpec, deliver, queue_email


class StatementError(Exception):
    def __init__(self, message: str):
        self.message = message
        super().__init__(message)


@dataclass(frozen=True)
class UnitLine:
    label: str
    balance: UnitBalance
    charges: list[tuple[str, date, Decimal]]
    payments: list[tuple[date, str, Decimal, bool]]


@dataclass(frozen=True)
class StatementRecipient:
    account: OwnerAccount
    email: str
    units: list[UnitLine]
    already_sent: bool


@dataclass(frozen=True)
class StatementRun:
    recipients: list[StatementRecipient]
    queued: int
    skipped_already: int
    dry_run: bool
    delivered: int = 0
    failed: int = 0


def dedupe_key(year: int, month: int) -> str:
    return f"statement:{year:04d}-{month:02d}"


def statement_window(year: int, month: int, today: date) -> tuple[date, date]:
    try:
        first = date(year, month, 1)
    except ValueError:
        raise StatementError("Невалиден месец.") from None
    if first > today:
        raise StatementError("Месецът още не е започнал.")
    last = date(year, month, calendar.monthrange(year, month)[1])
    return first, min(last, today)


def _already_sent(user, year: int, month: int) -> bool:
    return (
        OutgoingEmail.objects.filter(
            kind=OutgoingEmail.Kind.STATEMENT, user=user, dedupe_key=dedupe_key(year, month)
        )
        .exclude(status=OutgoingEmail.Status.SKIPPED)
        .exists()
    )


def _receipt(payment) -> str:
    return f", разписка {payment.receipt_number}" if payment.receipt_number else ""


def _unit_line(unit, year, month, first, as_of) -> UnitLine:
    charges = Charge.objects.filter(unit=unit, period__year=year, period__month=month)
    payments = Payment.objects.filter(unit=unit, paid_on__range=(first, as_of))
    return UnitLine(
        label=str(unit),
        balance=unit_balance(unit, as_of),
        charges=[
            (f"{c.charge_type.name} – {c.charge_type.fund.name}", c.due_date, c.amount)
            for c in charges.select_related("charge_type__fund").order_by("pk")
        ],
        payments=[
            (
                p.paid_on,
                p.get_method_display() + _receipt(p),
                p.amount,
                p.is_cancelled,
            )
            for p in payments.order_by("paid_on", "pk")
        ],
    )


def plan_statements(
    year: int, month: int, *, building=None, today: date | None = None
) -> list[StatementRecipient]:
    today = today or timezone.localdate()
    first, as_of = statement_window(year, month, today)
    seen: dict[int, OwnerAccount] = {}
    scopes = [building] if building is not None else list(Building.objects.order_by("pk"))
    for scope in scopes:
        for account in building_owner_accounts(scope, as_of, pref="statement"):
            seen.setdefault(account.pk, account)
    recipients = []
    for account in seen.values():
        units = list(owned_units(account.user, as_of).select_related("entrance"))
        if not units:
            continue
        recipients.append(
            StatementRecipient(
                account=account,
                email=account.user.email,
                units=[_unit_line(unit, year, month, first, as_of) for unit in units],
                already_sent=_already_sent(account.user, year, month),
            )
        )
    return recipients


def _spec(recipient: StatementRecipient, year, month, as_of, building) -> EmailSpec:
    rendered = render_email(
        "monthly_statement",
        {
            "period_label": f"{month:02d}.{year}",
            "as_of": as_of,
            "units": recipient.units,
            "my_units_url": absolute_url(reverse("accounts:my_units")),
            "profile_url": absolute_url(reverse("accounts:profile")) + "#notifications",
        },
    )
    return EmailSpec(
        to=recipient.email,
        kind=OutgoingEmail.Kind.STATEMENT,
        rendered=rendered,
        user=recipient.account.user,
        building=building,
        dedupe_key=dedupe_key(year, month),
    )


def send_statements(
    year: int,
    month: int,
    *,
    building=None,
    resend: bool = False,
    dry_run: bool = False,
    today: date | None = None,
) -> StatementRun:
    today = today or timezone.localdate()
    _, as_of = statement_window(year, month, today)
    if not dry_run:
        try:
            require_link_sending()
        except EmailConfigError as exc:
            raise StatementError(exc.message) from None
    recipients = plan_statements(year, month, building=building, today=today)
    if dry_run:
        fresh = sum(1 for r in recipients if resend or not r.already_sent)
        return StatementRun(recipients, fresh, len(recipients) - fresh, True)
    ids = []
    skipped = 0
    for recipient in recipients:
        with transaction.atomic():
            # The user row is the lock that makes the "already sent" check hold at commit.
            user = (
                type(recipient.account.user)
                .objects.select_for_update()
                .get(pk=recipient.account.user_id)
            )
            if not resend and _already_sent(user, year, month):
                skipped += 1
                continue
            row = queue_email(_spec(recipient, year, month, as_of, building), send=False)
            ids.append(row.pk)
    result = deliver(ids) if ids else None
    return StatementRun(
        recipients,
        len(ids),
        skipped,
        False,
        delivered=result.sent if result else 0,
        failed=result.failed if result else 0,
    )
