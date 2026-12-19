import json
import re
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from django.contrib import admin
from django.contrib.auth.models import Permission
from django.core.management import call_command
from django.test import Client, RequestFactory, override_settings
from django.urls import resolve, reverse
from django.utils import translation
from django.utils.translation import gettext
from unfold.admin import ModelAdmin, StackedInline, TabularInline
from unfold.sites import UnfoldAdminSite

from apps.accounts.templatetags.accounts_money import eur
from apps.adminui import display
from apps.adminui.buildings import SESSION_KEY
from apps.adminui.navigation import new_issues_badge, sidebar
from apps.billing.models import Charge, Period
from apps.community.models import Issue
from apps.expenses.models import FundOpeningBalance
from apps.notifications.models import OutgoingEmail
from apps.payments import balances
from apps.payments.models import Payment
from apps.payments.services import cancel_payment
from apps.registry.models import Building, Occupancy

D = Decimal
INDEX = "admin:index"

# Markers of unfold 0.110.x markup the tests rely on. A release that changes them fails here.
SIDEBAR_MARKER = 'id="nav-sidebar-inner"'
BADGE_MARKER = "sidebar-badge"
LABEL_CLASS = "rounded-default"  # the wrapper of unfold/helpers/label.html
PRICE_CELL_CLASS = "!text-end"
PROJECT_APPS = {
    "registry",
    "billing",
    "payments",
    "expenses",
    "community",
    "accounts",
    "notifications",
    "auth",
}
REPO = Path(__file__).resolve().parent.parent


def get(client, name, *args, **query):
    return client.get(reverse(name, args=args), query)


def page_of(client, name, *args, **query):
    response = get(client, name, *args, **query)
    assert response.status_code == 200
    return response.content.decode()


def has_label(page: str, text: str) -> bool:
    pattern = rf'class="[^"]*{LABEL_CLASS}[^"]*"\s*>\s*{re.escape(text)}\s*</span>'
    return re.search(pattern, page) is not None


def has_toolbar_link(page: str, url: str, title: str) -> bool:
    """The link in the page's toolbar (unfold's tab_action), not the one in the sidebar."""
    pattern = rf'href="{re.escape(url)}"class="cursor-pointer(?:(?!</li>).)*?{re.escape(title)}'
    return re.search(pattern, page, re.DOTALL) is not None


def card_value(page: str, key: str) -> str:
    pattern = rf'data-card="{key}">\s*<h3>[^<]*</h3>\s*<div class="adminui-value">([^<]*)</div>'
    match = re.search(pattern, page)
    assert match, f"no card {key}"
    return match.group(1).strip()


@pytest.fixture
def staff_with(django_user_model, otp_login):
    """A verified staff user (and its client) that holds exactly the given permissions."""
    counter = iter(range(1, 1000))

    def make(*codes):
        user = django_user_model.objects.create_user(
            f"staff{next(counter)}", password="x", is_staff=True
        )
        for code in codes:
            app_label, codename = code.split(".")
            user.user_permissions.add(
                Permission.objects.get(content_type__app_label=app_label, codename=codename)
            )
        client = Client()
        otp_login(client, user)
        return user, client

    return make


def sidebar_request(user, session=None):
    request = RequestFactory().get(reverse(INDEX))
    request.user = user
    request.session = {} if session is None else session
    return request


def sidebar_links(user):
    return {item["link"] for group in sidebar(sidebar_request(user)) for item in group["items"]}


@pytest.fixture
def world(
    fixed_today,
    building,
    make_unit,
    make_person,
    make_charge,
    make_charge_type,
    make_payment,
    make_expense,
    make_repair,
    make_issue,
):
    """One of everything the custom pages need, with obviously fake data."""
    unit = make_unit()
    owner = make_person(full_name="Иван Тестов", email="ivan.owner@example.com")
    Occupancy.objects.create(unit=unit, person=owner, role="owner", valid_from=date(2025, 1, 1))
    charge_type = make_charge_type(name="Поддръжка тест")
    make_charge(unit, (2026, 1), charge_type, D("100.00"), date(2026, 1, 10))
    FundOpeningBalance.objects.create(
        fund=charge_type.fund, as_of=date(2026, 1, 1), amount=D("500.00")
    )
    payment = make_payment(unit, D("60.00"), date(2026, 1, 20), method="cash", payer=owner)
    expense = make_expense(charge_type.fund, D("40.00"), date(2026, 1, 15))
    return {
        "building": building,
        "unit": unit,
        "owner": owner,
        "charge_type": charge_type,
        "payment": payment,
        "expense": expense,
        "repair": make_repair(),
        "issue": make_issue(),
    }


# --- integration -------------------------------------------------------------------------------


def test_admin_site_is_unfold():
    assert isinstance(admin.site, UnfoldAdminSite)
    project = [
        (model, model_admin)
        for model, model_admin in admin.site._registry.items()
        if model._meta.app_label in PROJECT_APPS
    ]
    assert len(project) > 20
    for model, model_admin in project:
        assert isinstance(model_admin, ModelAdmin), model


def test_admin_inlines_are_unfold():
    from apps.payments.admin import PaymentAllocationInline

    # PaymentAdmin builds its inline list in get_inlines, so it is added by hand.
    inlines = [PaymentAllocationInline]
    for model, model_admin in admin.site._registry.items():
        if model._meta.app_label in PROJECT_APPS:
            inlines += list(model_admin.inlines)
    assert len(inlines) > 4
    for inline in inlines:
        assert issubclass(inline, TabularInline | StackedInline), inline


def test_branding_has_no_django_or_unfold_name(admin_client):
    page = page_of(admin_client, INDEX)
    title = re.search(r"<title>(.*?)</title>", page, re.S).group(1)
    assert "Домоуправител" in title and "Django" not in title
    assert "Домоуправител" in page
    assert "Unfold" not in page and "Django administration" not in page


def test_no_external_assets(admin_client, world):
    urls = [
        reverse(INDEX),
        reverse("admin:payments_payment_changelist"),
        reverse("admin:registry_unit_change", args=[world["unit"].pk]),
    ]
    for url in urls:
        page = admin_client.get(url).content.decode()
        assert not re.search(r'(src|href)="https?://', page), url


def test_user_group_admin_unfold(admin_client, admin_user, make_person, make_owner_account):
    for name in ("admin:auth_user_changelist", "admin:auth_user_add", "admin:auth_group_add"):
        assert get(admin_client, name).status_code == 200
    assert get(admin_client, "admin:auth_group_changelist").status_code == 200
    assert get(admin_client, "admin:auth_user_change", admin_user.pk).status_code == 200
    assert get(admin_client, "admin:accounts_owneraccount_add").status_code == 200


# --- formatting ----------------------------------------------------------------------------------


def test_display_helpers():
    # SQLite hands back an unscaled sum; fmt_money must still print 2 decimals.
    assert display.fmt_money(D("1000.00000000000")) == eur(D("1000.00"))
    assert display.fmt_money(None) == "—"
    assert display.fmt_date(date(2027, 6, 5)) == "05.06.2027"
    assert display.fmt_date(None) == "—"
    # 22:30 UTC is already the next day in Sofia (a localdate() bug would show 30.06.2027).
    moment = datetime(2027, 6, 30, 22, 30, tzinfo=UTC)
    assert display.fmt_datetime(moment) == "01.07.2027 01:30"
    assert display.fmt_datetime(None) == "—"


def test_payment_changelist_formats(admin_client, fixed_today, building, make_unit, make_payment):
    unit = make_unit()
    make_payment(unit, D("12.50"), date(2027, 6, 15), method="cash")
    cancelled = make_payment(unit, D("7.00"), date(2027, 6, 16), method="cash")
    cancel_payment(cancelled, user=None, reason="грешка")
    page = page_of(admin_client, "admin:payments_payment_changelist")
    assert eur(D("12.50")) in page
    assert "15.06.2027" in page
    assert PRICE_CELL_CLASS in page
    assert has_label(page, "анулирано")
    assert has_label(page, "активно")


def test_status_labels(admin_client, make_issue, make_repair):
    make_issue()
    make_repair()
    OutgoingEmail.objects.create(
        to_email="a@example.com", subject="Тема", body="Текст", kind="account", status="failed"
    )
    expected = {
        "admin:community_issue_changelist": "нов",
        "admin:notifications_outgoingemail_changelist": "неуспешно",
        "admin:community_repair_changelist": "предложен",
    }
    for name, text in expected.items():
        assert has_label(page_of(admin_client, name), text), name


def test_list_search_filters_work(admin_client, make_issue, make_unit, make_payment):
    make_issue(title="Особена теч")
    make_issue(title="Друг сигнал")
    found = get(admin_client, "admin:community_issue_changelist", q="Особена")
    assert [i.title for i in found.context["cl"].result_list] == ["Особена теч"]

    unit = make_unit(number="77")
    make_unit(number="88")
    found = get(admin_client, "admin:registry_unit_changelist", q="77")
    assert [u.number for u in found.context["cl"].result_list] == ["77"]

    payment = make_payment(unit, D("10.00"), date(2026, 1, 5), method="cash")
    found = get(admin_client, "admin:payments_payment_changelist", q=payment.receipt_number)
    assert [p.pk for p in found.context["cl"].result_list] == [payment.pk]

    Period.objects.update_or_create(year=2026, month=1, defaults={"is_closed": True})
    Period.objects.get_or_create(year=2026, month=2)
    found = get(admin_client, "admin:billing_period_changelist", is_closed__exact="1")
    assert [(p.year, p.month) for p in found.context["cl"].result_list] == [(2026, 1)]


# --- navigation ----------------------------------------------------------------------------------

GROUPS = {
    "Ежедневно": [
        "Табло",
        "Ново плащане",
        "Плащания",
        "Длъжници",
        "Сигнали",
        "Нов разход",
    ],
    "Месечно": [
        "Начисляване на месеца",
        "Месечен отчет",
        "Книга на приходите и разходите",
        "Месечни извлечения по email",
    ],
    "Сграда": ["Сгради", "Входове", "Обекти", "Лица", "Заемания", "Импорт на обекти"],
    "Общуване": ["Обяви", "Ремонти", "Изходящи писма"],
    "Собственици": ["Акаунти", "Покани / линкове"],
    "Настройки": [
        "Фондове",
        "Видове задължения",
        "Периоди",
        "Категории разходи",
        "Начални салда",
        "Настройки на отчетите",
        "Настройки на разписки",
        "Потребители",
        "Групи",
    ],
    "Ръководство": ["Помощ"],
}


def test_sidebar_groups_superuser(admin_user, building):
    groups = sidebar(sidebar_request(admin_user))
    assert {g["title"]: [i["title"] for i in g["items"]] for g in groups} == GROUPS
    assert [g["title"] for g in groups] == list(GROUPS)
    links = {item["title"]: item["link"] for g in groups for item in g["items"]}
    assert links["Месечни извлечения по email"] == reverse(
        "admin:notifications_building_statements", args=[building.pk]
    )
    assert links["Импорт на обекти"] == reverse(
        "admin:registry_building_import_units", args=[building.pk]
    )


def test_sidebar_no_building(admin_user, db):
    titles = [i["title"] for g in sidebar(sidebar_request(admin_user)) for i in g["items"]]
    assert "Месечни извлечения по email" not in titles
    assert "Импорт на обекти" not in titles
    assert "Плащания" in titles


PROFILES = [
    (),
    ("payments.view_payment",),
    ("payments.view_payment", "expenses.view_expense"),
    ("payments.view_payment", "payments.add_payment"),
    ("billing.add_charge",),
    ("billing.add_charge", "billing.add_period"),
    ("notifications.send_statements",),
    ("community.view_issue",),
    (
        "registry.change_building",
        "registry.add_unit",
        "registry.change_unit",
        "registry.add_entrance",
    ),
]


@pytest.mark.parametrize("codes", PROFILES)
def test_nav_matches_page_access(admin_user, staff_with, building, codes):
    """An item is in the sidebar if and only if its page opens for that user."""
    universe = sidebar_links(admin_user)
    user, client = staff_with(*codes)
    shown = sidebar_links(user)
    assert shown <= universe
    for link in universe:
        status = client.get(link).status_code
        if link in shown:
            assert status == 200, (codes, link)
        else:
            assert status == 403, (codes, link)


def test_sidebar_html_hides_items(staff_with, building):
    _, client = staff_with("payments.view_payment")
    page = page_of(client, INDEX)
    assert reverse("admin:payments_payment_changelist") in page
    assert reverse("admin:billing_period_generate") not in page
    assert reverse("admin:expenses_expense_add") not in page


def test_sidebar_prefix_items_not_lit_together(admin_user, building):
    def lit(url_name, title):
        url = reverse(url_name)
        request = RequestFactory().get(url)
        request.user = admin_user
        request.session = {}
        request.resolver_match = resolve(url)
        items = [item for group in sidebar(request) for item in group["items"]]
        return next(item["active"] for item in items if item["title"] == title)

    assert lit("admin:payments_payment_changelist", "Плащания")
    assert not lit("admin:payments_payment_debtors", "Плащания")
    assert not lit("admin:payments_payment_add", "Плащания")
    assert lit("admin:billing_period_changelist", "Периоди")
    assert not lit("admin:billing_period_generate", "Периоди")


def test_issue_badge(admin_client, admin_user, staff_with, make_issue):
    make_issue()
    make_issue()
    make_issue(status=Issue.Status.RESOLVED)
    assert new_issues_badge(sidebar_request(admin_user)) == "2"
    page = page_of(admin_client, INDEX)
    assert re.search(rf"{BADGE_MARKER}[^>]*>\s*2\s*</span>", page)
    user, _ = staff_with("payments.view_payment")
    assert new_issues_badge(sidebar_request(user)) is None


def test_admin_requires_login_and_staff(client, django_user_model):
    response = client.get(reverse(INDEX))
    assert response.status_code == 302 and "/admin/login/" in response.url
    plain = django_user_model.objects.create_user("plain", password="x")
    client.force_login(plain, backend="apps.accounts.backends.UsernameOrEmailBackend")
    assert client.get(reverse(INDEX)).status_code == 403


# --- dashboard -----------------------------------------------------------------------------------

TODAY = date(2027, 6, 30)


@pytest.fixture
def home_data(
    fixed_today,
    set_now,
    building,
    make_unit,
    make_charge,
    make_charge_type,
    make_payment,
    make_expense,
    make_issue,
):
    set_now()
    units = [make_unit(number=str(n)) for n in (1, 2, 3)]
    charge_type = make_charge_type(name="Поддръжка тест")
    FundOpeningBalance.objects.create(
        fund=charge_type.fund, as_of=date(2027, 1, 1), amount=D("100.00")
    )
    for unit in units:
        make_charge(unit, (2027, 5), charge_type, D("10.00"), date(2027, 5, 10))
        make_charge(unit, (2027, 6), charge_type, D("10.00"), date(2027, 6, 10))
    make_payment(units[0], D("10.00"), date(2027, 6, 15))
    make_payment(units[1], D("10.00"), date(2027, 6, 15))
    mistake = make_payment(units[2], D("10.00"), date(2027, 6, 15))
    cancel_payment(mistake, user=None, reason="грешка")
    make_expense(charge_type.fund, D("5.00"), date(2027, 6, 20))
    make_issue(title="Нов сигнал едно")
    make_issue(title="Нов сигнал две")
    make_issue(title="Решен сигнал", status=Issue.Status.RESOLVED)
    OutgoingEmail.objects.create(
        to_email="a@example.com", subject="Т", body="Т", kind="account", status="failed"
    )
    OutgoingEmail.objects.create(
        to_email="b@example.com",
        subject="Т",
        body="Т",
        kind="account",
        status="sent",
        sent_at=datetime(2027, 6, 1, tzinfo=UTC),
    )
    return {"building": building, "units": units}


def test_dashboard_numbers_match_sources(home_data, admin_client):
    # home_data moves "now" to 2027; log in after that, or the session is already expired.
    building = home_data["building"]
    d = balances.dashboard(building, 2027, 6, TODAY)
    total_due = sum((b.due for b in balances.building_balances(building, TODAY)), D("0"))
    page = page_of(admin_client, INDEX)
    assert card_value(page, "collected") == eur(d.receipts)
    assert card_value(page, "total_due") == eur(total_due)
    assert card_value(page, "debtors") == str(d.debtors_count)
    assert eur(d.overdue_total) in page
    for row in d.report.rows:
        assert str(row.fund) in page
        assert eur(row.closing) in page
    assert card_value(page, "new_issues") == "2"
    assert card_value(page, "failed_emails") == "1"


def test_dashboard_lists(admin_client, fixed_today, building, make_unit, make_payment, make_issue):
    unit = make_unit()
    payments = [make_payment(unit, D("1.00"), date(2027, 6, day)) for day in range(1, 13)]
    issues = [make_issue(title=f"Сигнал {n}") for n in range(1, 7)]
    resolved = make_issue(title="Решен", status=Issue.Status.RESOLVED)
    page = page_of(admin_client, INDEX)

    def change_url(name, obj):
        return reverse(name, args=[obj.pk])

    for payment in payments[2:]:
        assert change_url("admin:payments_payment_change", payment) in page
    for payment in payments[:2]:
        assert change_url("admin:payments_payment_change", payment) not in page
    assert page.index(change_url("admin:payments_payment_change", payments[-1])) < page.index(
        change_url("admin:payments_payment_change", payments[2])
    )
    for issue in issues[1:]:
        assert change_url("admin:community_issue_change", issue) in page
    assert change_url("admin:community_issue_change", issues[0]) not in page
    assert change_url("admin:community_issue_change", resolved) not in page


def test_dashboard_cards_hidden_without_perms(staff_with, home_data):
    _, client = staff_with()
    page = page_of(client, INDEX)
    assert "€" not in page
    assert "Тестов блок" not in page
    assert "Нов сигнал едно" not in page
    assert 'data-card="' not in page
    for name in ("admin:payments_payment_add", "admin:expenses_expense_add"):
        assert reverse(name) not in page
    assert "Последни плащания" not in page

    _, client = staff_with("community.view_issue")
    page = page_of(client, INDEX)
    assert 'data-card="new_issues"' in page and "Нов сигнал едно" in page
    assert 'data-card="collected"' not in page
    assert "Последни плащания" not in page


def test_dashboard_building_selector(admin_client, building):
    page = page_of(admin_client, INDEX)
    assert 'name="building"' not in page

    second = Building.objects.create(name="Яворов блок", address="ул. Втора 2, Тестов град")
    page = page_of(admin_client, INDEX)
    assert 'name="building"' in page and f"{building.name} · месец" in page

    page = page_of(admin_client, INDEX, building=second.pk)
    assert f"{second.name} · месец" in page
    assert admin_client.session[SESSION_KEY] == second.pk
    assert f"{second.name} · месец" in page_of(admin_client, INDEX)

    for bad in ("abc", "999999", "９", "9" * 5000):
        assert f"{second.name} · месец" in page_of(admin_client, INDEX, building=bad)
        assert admin_client.session[SESSION_KEY] == second.pk

    Building.objects.filter(pk=second.pk).delete()
    page = page_of(admin_client, INDEX)
    assert f"{building.name} · месец" in page and 'name="building"' not in page


def test_sidebar_links_follow_building_switch(admin_client, building):
    second = Building.objects.create(name="Яворов блок", address="ул. Втора 2, Тестов град")
    page_of(admin_client, INDEX, building=building.pk)
    assert admin_client.session[SESSION_KEY] == building.pk

    page = page_of(admin_client, INDEX, building=second.pk)
    for name in ("registry_building_import_units", "notifications_building_statements"):
        assert reverse(f"admin:{name}", args=[second.pk]) in page
        assert reverse(f"admin:{name}", args=[building.pk]) not in page


def test_dashboard_no_buildings(admin_client, db):
    assert "Няма въведени сгради." in page_of(admin_client, INDEX)


def test_dashboard_no_writes(admin_client, fixed_today, building, make_unit, make_payment):
    make_payment(make_unit(), D("5.00"), date(2027, 5, 15))
    models = (Payment, Charge, Period, Issue, OutgoingEmail)
    before = [model.objects.count() for model in models]
    page_of(admin_client, INDEX)
    assert [model.objects.count() for model in models] == before
    assert not Period.objects.filter(year=2027, month=6).exists()


def test_required_choice_fields_keep_blank_option(admin_client, admin_user, building):
    from apps.billing.models import ChargeType

    model_admin = admin.site._registry[ChargeType]
    request = sidebar_request(admin_user)
    method = model_admin.formfield_for_choice_field(ChargeType._meta.get_field("method"), request)
    assert method.choices[0][0] == ""
    scope = model_admin.formfield_for_choice_field(ChargeType._meta.get_field("scope"), request)
    assert "" not in [value for value, _label in scope.choices]

    page = page_of(admin_client, "admin:billing_chargetype_add")
    assert re.search(r'<select[^>]*name="method"[^>]*>\s*<option value=""', page)
    response = admin_client.post(
        reverse("admin:billing_chargetype_add"), {"name": "Тест", "building": building.pk}
    )
    errors = response.context["adminform"].form.errors
    assert {"frequency", "amount_mode", "method"} <= set(errors)


# --- translations --------------------------------------------------------------------------------


def test_unfold_strings_bulgarian(admin_client):
    with translation.override("bg"):
        for text in ("Select value", "Select action", "All applications"):
            assert gettext(text) != text
        actual = gettext("Save")
    with override_settings(LOCALE_PATHS=[]), translation.override("bg"):
        expected = gettext("Save")
    assert actual == expected != "Save"
    assert "Select action" not in page_of(admin_client, "admin:payments_payment_changelist")


# --- custom pages --------------------------------------------------------------------------------


def _urls(w):
    unit, building = w["unit"].pk, w["building"].pk
    month = f"?building={building}&month=2026-01"
    changelist = {
        "payment": reverse("admin:payments_payment_changelist"),
        "expense": reverse("admin:expenses_expense_changelist"),
        "person": reverse("admin:registry_person_changelist"),
    }
    return {
        "payments_dashboard": ("get", reverse("admin:payments_payment_dashboard") + month, None),
        "debtors": ("get", reverse("admin:payments_payment_debtors"), None),
        "balance": ("get", reverse("admin:payments_payment_balance") + f"?unit={unit}", None),
        "payment_add": ("get", reverse("admin:payments_payment_add"), None),
        "payment_change": (
            "get",
            reverse("admin:payments_payment_change", args=[w["payment"].pk]),
            None,
        ),
        "monthly_report": ("get", reverse("admin:expenses_expense_monthly_report") + month, None),
        "cash_book": (
            "get",
            reverse("admin:expenses_expense_cash_book")
            + f"?building={building}&date_from=2026-01-01&date_to=2026-01-31",
            None,
        ),
        "generate": ("get", reverse("admin:billing_period_generate"), None),
        "generate_preview": (
            "post",
            reverse("admin:billing_period_generate"),
            {"action": "preview", "building": building, "month": "2027-06"},
        ),
        "allocation": (
            "get",
            reverse("admin:billing_chargetype_allocation", args=[w["charge_type"].pk])
            + "?month=2027-06",
            None,
        ),
        "repair_allocate": (
            "get",
            reverse("admin:community_repair_allocate", args=[w["repair"].pk]),
            None,
        ),
        "import_units": (
            "get",
            reverse("admin:registry_building_import_units", args=[building]),
            None,
        ),
        "statements": (
            "get",
            reverse("admin:notifications_building_statements", args=[building]),
            None,
        ),
        "cancel_payment": (
            "post",
            changelist["payment"],
            {"action": "cancel_payments", "_selected_action": [w["payment"].pk]},
        ),
        "cancel_expense": (
            "post",
            changelist["expense"],
            {"action": "cancel_expenses", "_selected_action": [w["expense"].pk]},
        ),
        "invitation_link": (
            "post",
            changelist["person"],
            {"action": "create_invitation_action", "_selected_action": [w["owner"].pk]},
        ),
    }


PAGE_NAMES = [
    "payments_dashboard",
    "debtors",
    "balance",
    "payment_add",
    "payment_change",
    "monthly_report",
    "cash_book",
    "generate",
    "generate_preview",
    "allocation",
    "repair_allocate",
    "import_units",
    "statements",
    "cancel_payment",
    "cancel_expense",
    "invitation_link",
]


def _open(client, spec):
    method, url, data = spec
    return client.post(url, data) if method == "post" else client.get(url)


@pytest.mark.parametrize("name", PAGE_NAMES)
def test_custom_pages_smoke(name, admin_client, client, staff_with, world):
    spec = _urls(world)[name]

    page = _open(admin_client, spec)
    assert page.status_code == 200
    body = page.content.decode()
    assert SIDEBAR_MARKER in body
    assert 'class="adminui-breadcrumbs"' in body

    _, nobody = staff_with()
    denied = _open(nobody, spec)
    assert denied.status_code == 403
    text = denied.content.decode()
    for secret in ("Тестов блок", "Иван Тестов", "Поддръжка тест"):
        assert secret not in text

    assert _open(client, spec).status_code == 302


def test_unit_due_json_keys(admin_client, world):
    response = get(admin_client, "admin:payments_payment_unit_due", unit=world["unit"].pk)
    assert response.status_code == 200
    assert set(response.json()) == {"due", "advance", "overdue"}


def test_admin_tables_scroll_wrapped():
    templates = [REPO / "templates/admin/index.html"]
    templates += (REPO / "apps").glob("*/templates/admin/**/*.html")
    assert len(templates) > 15
    for path in templates:
        text = path.read_text(encoding="utf-8")
        for match in re.finditer(r'<table|\{%\s*include\s+"[^"]*_table\.html"', text):
            before = text[: match.start()].rstrip()
            assert before.endswith('<div class="adminui-scroll">'), (path.name, match.group())


def test_object_tools_links_present(admin_client, world):
    building = world["building"].pk
    page = page_of(admin_client, "admin:registry_building_change", building)
    import_url = reverse("admin:registry_building_import_units", args=[building])
    assert has_toolbar_link(page, import_url, "Импорт на обекти от CSV")
    statements_url = reverse("admin:notifications_building_statements", args=[building])
    assert has_toolbar_link(page, statements_url, "Месечни извлечения по email")

    page = page_of(admin_client, "admin:payments_payment_changelist")
    for name, title in (
        ("dashboard", "Табло"),
        ("debtors", "Длъжници"),
        ("balance", "Баланс на обект"),
    ):
        assert has_toolbar_link(page, reverse(f"admin:payments_payment_{name}"), title)

    page = page_of(admin_client, "admin:billing_period_changelist")
    assert has_toolbar_link(page, reverse("admin:billing_period_generate"), "Начисли за месец")

    charge_type = world["charge_type"].pk
    page = page_of(admin_client, "admin:billing_chargetype_change", charge_type)
    allocation_url = reverse("admin:billing_chargetype_allocation", args=[charge_type])
    assert has_toolbar_link(page, allocation_url, "Преглед на разпределението")

    repair = world["repair"].pk
    page = page_of(admin_client, "admin:community_repair_change", repair)
    allocate_url = reverse("admin:community_repair_allocate", args=[repair])
    assert has_toolbar_link(page, allocate_url, "Разпредели като задължение")


def test_payment_form_js_contract(admin_client):
    page = page_of(admin_client, "admin:payments_payment_add")
    assert re.search(r'<select[^>]*id="id_unit"', page)
    assert 'id="id_amount"' in page
    assert "data-unit-due-url" in page
    assert "payments/payment_form.js" in page


# --- static files --------------------------------------------------------------------------------


def test_collectstatic_manifest(tmp_path, settings):
    """The slowest test here: the real manifest storage must cope with unfold's files."""
    storages = {
        **settings.STORAGES,
        "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
    }
    with override_settings(STATIC_ROOT=str(tmp_path), STORAGES=storages):
        call_command("collectstatic", interactive=False, verbosity=0)
    paths = json.loads((tmp_path / "staticfiles.json").read_text(encoding="utf-8"))["paths"]
    for name in ("unfold/css/styles.css", "adminui/admin.css", "payments/payment_form.js"):
        assert name in paths
