"""The admin home („Табло“): cards, quick actions and two short lists for one building and month.

Read-only: every number comes from an existing function (`apps.payments.balances`) or from a thin
`count()`, and every card, link and list is shown only to a user who may open its source page.
The only write is the session key set by `select_building`.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from urllib.parse import urlencode

from django.urls import reverse
from django.utils import timezone

from apps.community.models import Announcement, Issue
from apps.expenses.models import Expense
from apps.notifications.models import OutgoingEmail
from apps.payments import balances
from apps.payments.models import Payment
from apps.registry.models import Building

from . import permissions as perms
from .buildings import select_building
from .display import fmt_money

RECENT_PAYMENTS = 10
RECENT_ISSUES = 5
NO_BUILDINGS = "Няма въведени сгради."


@dataclass(frozen=True)
class Card:
    key: str
    title: str
    value: str
    sub: str | None = None
    link: str | None = None
    rows: list[tuple[str, str]] | None = None


@dataclass(frozen=True)
class Link:
    title: str
    url: str
    icon: str


@dataclass(frozen=True)
class HomeData:
    building: Building | None
    buildings: list[Building]
    month_label: str
    today: date
    cards: list[Card]
    actions: list[Link]
    more_links: list[Link]
    recent_payments: list[Payment] | None
    new_issues: list[Issue] | None
    empty_reason: str | None


def _url(name: str, **params) -> str:
    url = reverse(name)
    return f"{url}?{urlencode(params)}" if params else url


def _cards(request, building, today, *, can_pay: bool, can_report: bool) -> list[Card]:
    cards = []
    month = f"{today:%Y-%m}"
    if building is not None and (can_pay or can_report):
        # One monthly replay feeds the receipts, debtors and funds cards.
        data = balances.dashboard(building, today.year, today.month, today)
        if can_pay:
            total_due = sum(
                (unit.due for unit in balances.building_balances(building, today)), Decimal("0")
            )
            cards += [
                Card(
                    "collected",
                    "Събрано този месец",
                    fmt_money(data.receipts),
                    link=_url(
                        "admin:payments_payment_dashboard", building=building.pk, month=month
                    ),
                ),
                Card(
                    "total_due",
                    "Общо дължимо",
                    fmt_money(total_due),
                    link=reverse("admin:payments_payment_balance"),
                ),
                Card(
                    "debtors",
                    "Длъжници",
                    str(data.debtors_count),
                    sub=f"просрочени {fmt_money(data.overdue_total)}",
                    link=_url(
                        "admin:payments_payment_debtors",
                        building=building.pk,
                        as_of=today.isoformat(),
                    ),
                ),
            ]
        if can_report:
            rows = [(str(row.fund), fmt_money(row.closing)) for row in data.report.rows]
            rows.append(("Неразпределени аванси", fmt_money(data.report.advances_closing)))
            cards.append(
                Card(
                    "funds",
                    "Салдо по фондове",
                    fmt_money(data.report.grand_closing),
                    link=_url(
                        "admin:expenses_expense_monthly_report",
                        building=building.pk,
                        month=month,
                    ),
                    rows=rows,
                )
            )
    if building is not None and perms.can_view(request, Issue):
        count = Issue.objects.filter(building=building, status=Issue.Status.NEW).count()
        cards.append(
            Card(
                "new_issues",
                "Нови сигнали",
                str(count),
                link=_url(
                    "admin:community_issue_changelist",
                    building__id__exact=building.pk,
                    status__exact=Issue.Status.NEW,
                ),
            )
        )
    if perms.can_view(request, OutgoingEmail):
        failed = OutgoingEmail.objects.filter(status=OutgoingEmail.Status.FAILED).count()
        cards.append(
            Card(
                "failed_emails",
                "Писма с грешка",
                str(failed),
                link=_url("admin:notifications_outgoingemail_changelist", status__exact="failed"),
            )
        )
    return cards


def _actions(request, building, today, *, can_pay: bool, can_report: bool) -> list[Link]:
    debtors_url = reverse("admin:payments_payment_debtors")
    report_url = reverse("admin:expenses_expense_monthly_report")
    if building is not None:
        debtors_url = _url("admin:payments_payment_debtors", building=building.pk, as_of=str(today))
        report_url = _url(
            "admin:expenses_expense_monthly_report", building=building.pk, month=f"{today:%Y-%m}"
        )
    candidates = [
        (
            perms.can_add(request, Payment),
            Link("Ново плащане", reverse("admin:payments_payment_add"), "add_card"),
        ),
        (
            perms.can_add(request, Expense),
            Link("Нов разход", reverse("admin:expenses_expense_add"), "receipt_long"),
        ),
        (
            perms.can_generate_charges(request),
            Link("Начисли месеца", reverse("admin:billing_period_generate"), "calendar_month"),
        ),
        (
            perms.can_add(request, Announcement),
            Link("Нова обява", reverse("admin:community_announcement_add"), "campaign"),
        ),
        (can_pay, Link("Длъжници", debtors_url, "warning")),
        (can_report, Link("Месечен отчет", report_url, "summarize")),
    ]
    return [link for allowed, link in candidates if allowed]


def _more_links(request, *, can_pay: bool) -> list[Link]:
    candidates = [
        (
            can_pay,
            Link("Табло на плащанията", reverse("admin:payments_payment_dashboard"), "dashboard"),
        ),
        (can_pay, Link("Баланс на обект", reverse("admin:payments_payment_balance"), "balance")),
        (
            perms.can_view(request, Expense),
            Link("Разходи", reverse("admin:expenses_expense_changelist"), "receipt_long"),
        ),
    ]
    return [link for allowed, link in candidates if allowed]


def build_dashboard(request) -> HomeData:
    building, buildings = select_building(request)
    today = timezone.localdate()
    can_pay = perms.passes(Payment, "_require_view", request)
    can_report = perms.passes(Expense, "_require_reports", request)
    can_issues = perms.can_view(request, Issue)

    cards = _cards(request, building, today, can_pay=can_pay, can_report=can_report)
    recent_payments = None
    new_issues = None
    if building is not None and can_pay:
        recent_payments = list(
            Payment.objects.filter(building=building).select_related("unit__entrance")[
                :RECENT_PAYMENTS
            ]
        )
    if building is not None and can_issues:
        new_issues = list(
            Issue.objects.filter(building=building, status=Issue.Status.NEW)
            .select_related("unit__entrance")
            .order_by("-created_at", "-pk")[:RECENT_ISSUES]
        )
    # A building name is data too: show the selector only to a user who sees some building data.
    has_building_data = (
        any(card.key != "failed_emails" for card in cards)
        or recent_payments is not None
        or new_issues is not None
    )
    return HomeData(
        building=building if has_building_data else None,
        buildings=buildings if len(buildings) > 1 and has_building_data else [],
        month_label=f"{today:%m.%Y}",
        today=today,
        cards=cards,
        actions=_actions(request, building, today, can_pay=can_pay, can_report=can_report),
        more_links=_more_links(request, can_pay=can_pay),
        recent_payments=recent_payments,
        new_issues=new_issues,
        empty_reason=NO_BUILDINGS if building is None else None,
    )


def dashboard_callback(request, context: dict) -> dict:
    context["title"] = "Табло"
    context["dashboard"] = build_dashboard(request)
    return context
