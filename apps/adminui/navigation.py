"""The Bulgarian admin sidebar.

Every item is checked here, so a user sees exactly the pages they can open
(`test_nav_matches_page_access`). Models are resolved through the app registry at call time.
"""

from django.apps import apps
from django.urls import reverse

from . import permissions as perms
from .buildings import current_building

ISSUES_BADGE = "apps.adminui.navigation.new_issues_badge"


def _item(title: str, icon: str, url_name: str, *args, **extra) -> dict:
    return {"title": title, "icon": icon, "link": reverse(url_name, args=args), **extra}


def _list(request, title: str, icon: str, label: str) -> dict | None:
    """A changelist link, shown to whoever may view that model."""
    model = apps.get_model(label)
    if not perms.can_view(request, model):
        return None
    meta = model._meta
    return _item(title, icon, f"admin:{meta.app_label}_{meta.model_name}_changelist")


def _add(request, title: str, icon: str, label: str) -> dict | None:
    model = apps.get_model(label)
    if not perms.can_add(request, model):
        return None
    meta = model._meta
    return _item(title, icon, f"admin:{meta.app_label}_{meta.model_name}_add")


def _when(allowed: bool, title: str, icon: str, url_name: str, *args) -> dict | None:
    return _item(title, icon, url_name, *args) if allowed else None


def _active_except(request, item: dict | None, *url_names: str) -> dict | None:
    """Highlight a list item on its own pages, but not on those of items whose URL it prefixes.

    unfold matches "link in request.path", which would light „Плащания“ up on „Длъжници“.
    """
    if item:
        match = request.resolver_match
        item["active"] = item["link"] in request.path and (
            match is None or match.url_name not in url_names
        )
    return item


def sidebar(request) -> list[dict]:
    """The groups this user may see; items they may not open and empty groups are left out."""
    building = current_building(request)
    building_args = [building.pk] if building else []
    can_pay = perms.passes(apps.get_model("payments.Payment"), "_require_view", request)
    can_report = perms.passes(apps.get_model("expenses.Expense"), "_require_reports", request)

    issues = _list(request, "Сигнали", "report", "community.Issue")
    if issues:
        issues["badge"] = ISSUES_BADGE
    index_url = reverse("admin:index")
    help_url = reverse("admin_help")

    groups = {
        "Ежедневно": [
            _item("Табло", "dashboard", "admin:index", active=request.path == index_url),
            _add(request, "Ново плащане", "add_card", "payments.Payment"),
            _active_except(
                request,
                _list(request, "Плащания", "payments", "payments.Payment"),
                "payments_payment_add",
                "payments_payment_debtors",
            ),
            _when(can_pay, "Длъжници", "warning", "admin:payments_payment_debtors"),
            issues,
            _add(request, "Нов разход", "receipt_long", "expenses.Expense"),
        ],
        "Месечно": [
            _when(
                perms.can_generate_charges(request),
                "Начисляване на месеца",
                "calendar_month",
                "admin:billing_period_generate",
            ),
            _when(
                can_report, "Месечен отчет", "summarize", "admin:expenses_expense_monthly_report"
            ),
            _when(
                can_report,
                "Книга на приходите и разходите",
                "menu_book",
                "admin:expenses_expense_cash_book",
            ),
            _when(
                building is not None and perms.can_send_statements(request),
                "Месечни извлечения по email",
                "forward_to_inbox",
                "admin:notifications_building_statements",
                *building_args,
            ),
        ],
        "Сграда": [
            _active_except(
                request,
                _list(request, "Сгради", "apartment", "registry.Building"),
                "registry_building_import_units",
            ),
            _list(request, "Входове", "door_front", "registry.Entrance"),
            _list(request, "Обекти", "home_work", "registry.Unit"),
            _list(request, "Лица", "group", "registry.Person"),
            _list(request, "Заемания", "key", "registry.Occupancy"),
            _when(
                building is not None and perms.can_import_units(request, building),
                "Импорт на обекти",
                "upload_file",
                "admin:registry_building_import_units",
                *building_args,
            ),
        ],
        "Общуване": [
            _list(request, "Обяви", "campaign", "community.Announcement"),
            _list(request, "Ремонти", "construction", "community.Repair"),
            _list(request, "Изходящи писма", "mail", "notifications.OutgoingEmail"),
        ],
        "Собственици": [
            _list(request, "Акаунти", "person", "accounts.OwnerAccount"),
            _list(request, "Покани / линкове", "link", "accounts.Invitation"),
        ],
        "Настройки": [
            _list(request, "Фондове", "account_balance", "billing.Fund"),
            _list(request, "Видове задължения", "list_alt", "billing.ChargeType"),
            _active_except(
                request,
                _list(request, "Периоди", "event", "billing.Period"),
                "billing_period_generate",
            ),
            _list(request, "Категории разходи", "category", "expenses.ExpenseCategory"),
            _list(request, "Начални салда", "savings", "expenses.FundOpeningBalance"),
            _list(request, "Настройки на отчетите", "tune", "expenses.ReportSettings"),
            _list(request, "Настройки на разписки", "receipt", "payments.ReceiptSettings"),
            _list(request, "Потребители", "manage_accounts", "auth.User"),
            _list(request, "Групи", "groups", "auth.Group"),
        ],
        "Ръководство": [_item("Помощ", "help", "admin_help", active=request.path == help_url)],
    }
    result = []
    for title, items in groups.items():
        items = [item for item in items if item]
        if items:
            result.append({"title": title, "items": items})
    return result


def new_issues_badge(request) -> str | None:
    """The number of new issues for the „Сигнали“ item; None hides the badge."""
    from apps.community.models import Issue

    if not perms.can_view(request, Issue):
        return None
    count = Issue.objects.filter(status=Issue.Status.NEW).count()
    return str(count) if count else None
