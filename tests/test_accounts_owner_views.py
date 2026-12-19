from datetime import date, datetime
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.urls import get_resolver, reverse

from apps.accounts.owner_data import owner_statement
from apps.accounts.templatetags.accounts_money import eur
from apps.expenses.reports import monthly_report
from apps.payments.balances import unit_balance, unit_statement
from apps.payments.models import Payment
from apps.payments.services import cancel_payment, record_payment
from apps.registry.models import Building, Entrance

BACKEND = "apps.accounts.backends.UsernameOrEmailBackend"
D = Decimal
FOREIGN_NAMES = (
    "Съсобственик Втори",
    "Чужд Собственик",
    "Бивш Собственик",
    "Петко Платецов",
    "Касиер Касиеров",
    "Николай Наемателов",
    "Стоян Чуждов",
)

pytestmark = pytest.mark.usefixtures("fixed_today")


@pytest.fixture
def world(
    set_now,
    make_person,
    make_owner_account,
    make_unit,
    own,
    make_charge,
    make_charge_type,
    building,
):
    set_now(datetime(2027, 6, 30, 12, 0))
    user_model = get_user_model()
    cashier = user_model.objects.create_user(
        "cashier", password="x", is_staff=True, first_name="Касиер", last_name="Касиеров"
    )
    people = {
        "a": make_person(full_name="Собственик Първи"),
        "b": make_person(full_name="Съсобственик Втори"),
        "c": make_person(full_name="Чужд Собственик"),
        "d": make_person(full_name="Бивш Собственик"),
        "tenant": make_person(full_name="Николай Наемателов"),
    }
    accounts = {key: make_owner_account(people[key]) for key in "abcd"}
    other_building = Building.objects.create(name="Втори блок", address="ул. Втора 2")
    other_entrance = Entrance.objects.create(building=other_building, name="В")
    u1 = make_unit()
    u2 = make_unit(entrance=other_entrance)
    u3 = make_unit(number="Д-99")
    u4 = make_unit()
    own(u1, people["a"])
    own(u2, people["a"])
    own(u2, people["b"])
    own(u3, people["c"])
    own(u4, people["d"], valid_to=date(2027, 6, 29))
    own(u1, people["tenant"], role="tenant")
    charge_type = make_charge_type()
    make_charge(u1, (2027, 5), charge_type, D("100.00"), date(2027, 5, 10))
    make_charge(u3, (2027, 5), charge_type, D("70.00"), date(2027, 5, 10))
    make_charge(u4, (2027, 5), charge_type, D("30.00"), date(2027, 5, 10))

    def pay(unit, amount, paid_on, method, **kwargs):
        payment = Payment(unit=unit, amount=amount, paid_on=paid_on, method=method, **kwargs)
        return record_payment(payment, user=cashier)

    cash = pay(u1, D("40.00"), date(2027, 5, 20), "cash", payer_name="Петко Платецов")
    pay(u1, D("5.00"), date(2027, 5, 21), "bank", reference="REF-1")
    for amount in ("11.00", "12.00"):
        wrong = pay(u1, D(amount), date(2027, 5, 22), "cash", payer_name="Петко Платецов")
        cancel_payment(wrong, user=cashier, reason="Стоян Чуждов е сгрешил")
    foreign_cash = pay(u3, D("9.00"), date(2027, 5, 23), "cash")
    return {
        "people": people,
        "accounts": accounts,
        "units": {"u1": u1, "u2": u2, "u3": u3, "u4": u4},
        "cash": cash,
        "foreign_cash": foreign_cash,
        "building": building,
        "other_building": other_building,
    }


def login(client, account):
    client.force_login(account.user, backend=BACKEND)


def page_urls(world):
    u1, u2 = world["units"]["u1"], world["units"]["u2"]
    return {
        "my_units": reverse("accounts:my_units"),
        "owner_unit": reverse("accounts:owner_unit", args=[u1.pk]),
        "owner_unit_2": reverse("accounts:owner_unit", args=[u2.pk]),
        "owner_statement_print": reverse("accounts:owner_statement_print", args=[u1.pk]),
        "owner_receipt": reverse("accounts:owner_receipt", args=[u1.pk, world["cash"].pk]),
        "owner_building_report": reverse(
            "accounts:owner_building_report", args=[world["building"].pk]
        ),
        "announcements": reverse("community:announcements"),
        "repairs": reverse("community:repairs"),
        "issues": reverse("community:issues"),
        "issue_new": reverse("community:issue_new"),
    }


def target(name, unit, world, payment=None):
    if name == "owner_unit":
        return reverse("accounts:owner_unit", args=[unit.pk])
    if name == "owner_statement_print":
        return reverse("accounts:owner_statement_print", args=[unit.pk])
    if name == "owner_receipt":
        return reverse("accounts:owner_receipt", args=[unit.pk, payment.pk])
    return reverse("accounts:owner_building_report", args=[unit.entrance.building_id])


OWNER_PAGES = ["owner_unit", "owner_statement_print", "owner_receipt", "owner_building_report"]


def own_payment(world):
    return world["cash"]


@pytest.mark.parametrize("name", OWNER_PAGES)
def test_own_object_200(client, world, name):
    login(client, world["accounts"]["a"])
    url = target(name, world["units"]["u1"], world, world["cash"])
    assert client.get(url).status_code == 200


@pytest.mark.parametrize("name", OWNER_PAGES)
def test_foreign_object_404(client, world, name):
    login(client, world["accounts"]["a"])
    url = target(name, world["units"]["u3"], world, world["foreign_cash"])
    if name == "owner_building_report":
        # u3 shares a building with u1, which "a" owns; use a building "a" has nothing in.
        foreign = Building.objects.create(name="Чужд блок", address="ул. Чужда 3")
        url = reverse("accounts:owner_building_report", args=[foreign.pk])
    assert client.get(url).status_code == 404


@pytest.mark.parametrize("name", OWNER_PAGES)
def test_anonymous_redirects_to_login(client, world, name):
    url = target(name, world["units"]["u1"], world, world["cash"])
    response = client.get(url)
    assert response.status_code == 302 and response.url == f"/accounts/login/?next={url}"


@pytest.mark.parametrize("name", OWNER_PAGES)
def test_expired_ownership_404(client, world, name):
    login(client, world["accounts"]["d"])
    unit = world["units"]["u4"]
    assert client.get(target(name, unit, world, world["cash"])).status_code == 404


def test_receipt_of_foreign_unit_payment_404_even_with_own_unit_id(client, world):
    login(client, world["accounts"]["a"])
    url = reverse(
        "accounts:owner_receipt", args=[world["units"]["u1"].pk, world["foreign_cash"].pk]
    )
    assert client.get(url).status_code == 404


def test_receipt_for_bank_payment_404(client, world):
    login(client, world["accounts"]["a"])
    bank = Payment.objects.get(method="bank")
    url = reverse("accounts:owner_receipt", args=[world["units"]["u1"].pk, bank.pk])
    assert client.get(url).status_code == 404


def test_my_units_anonymous_redirect(client, world):
    assert client.get("/my/").url == "/accounts/login/?next=/my/"


def test_my_units_lists_both_units(client, world):
    login(client, world["accounts"]["a"])
    content = client.get("/my/").content.decode()
    assert str(world["units"]["u1"]) in content and "Втори блок" in content
    assert content.count("/my/units/") >= 2


def test_my_units_excludes_expired_and_foreign(client, world):
    login(client, world["accounts"]["d"])
    content = client.get("/my/").content.decode()
    assert "Няма свързани обекти" in content and "Д-99" not in content
    login(client, world["accounts"]["a"])
    assert "Д-99" not in client.get("/my/").content.decode()


def test_user_without_account_sees_empty_page(client, db, django_user_model):
    user = django_user_model.objects.create_user("plain", password="x")
    client.force_login(user, backend=BACKEND)
    response = client.get("/my/")
    assert response.status_code == 200 and "Няма свързани обекти" in response.content.decode()
    assert client.get("/my/units/1/").status_code == 404


def test_unit_visible_to_both_co_owners(client, world):
    url = reverse("accounts:owner_unit", args=[world["units"]["u2"].pk])
    for key in ("a", "b"):
        login(client, world["accounts"][key])
        assert client.get(url).status_code == 200


def test_my_units_numbers_match_unit_balance(client, world, fixed_today):
    login(client, world["accounts"]["a"])
    content = client.get("/my/").content.decode()
    balance = unit_balance(world["units"]["u1"], fixed_today)
    for value in (balance.due, balance.advance, balance.overdue):
        assert eur(value) in content


def test_unit_statement_matches_unit_statement(client, world, fixed_today):
    unit = world["units"]["u1"]
    login(client, world["accounts"]["a"])
    content = client.get(reverse("accounts:owner_unit", args=[unit.pk])).content.decode()
    statement = unit_statement(unit, fixed_today, fixed_today)
    assert content.count("<tr>") >= len(statement.lines)
    for line in statement.lines:
        assert eur(line.running) in content
    assert eur(statement.final_saldo) in content


def test_building_report_matches_monthly_report(client, world, fixed_today):
    login(client, world["accounts"]["a"])
    url = reverse("accounts:owner_building_report", args=[world["building"].pk])
    content = client.get(url + "?month=2027-05").content.decode()
    report = monthly_report(world["building"], 2027, 5, fixed_today)
    assert eur(report.totals.collected) in content
    assert eur(report.grand_closing) in content
    assert eur(report.charged) in content
    for row in report.rows:
        assert eur(row.closing) in content


def test_building_report_has_no_debtor_units(client, world):
    login(client, world["accounts"]["a"])
    url = reverse("accounts:owner_building_report", args=[world["building"].pk])
    content = client.get(url + "?month=2027-06").content.decode()
    assert "Д-99" not in content and "длъжници" not in content.lower()
    assert "просрочие" not in content.lower()


@pytest.mark.parametrize("month", ["2027-07", "abc", "2027-13"])
def test_building_report_invalid_or_future_month_form_error(client, world, month):
    login(client, world["accounts"]["a"])
    url = reverse("accounts:owner_building_report", args=[world["building"].pk])
    response = client.get(url, {"month": month})
    assert response.status_code == 200
    assert response.context["report"] is None
    assert response.context["form"].errors


def test_no_other_person_names_on_owner_pages(client, world):
    login(client, world["accounts"]["a"])
    urls = page_urls(world)
    urls["profile"] = reverse("accounts:profile")
    for name, url in urls.items():
        content = client.get(url).content.decode()
        for foreign in FOREIGN_NAMES:
            assert foreign not in content, f"{foreign} leaked on {name}"
    assert "Собственик Първи" in client.get(urls["profile"]).content.decode()


def test_cancelled_line_text_from_payment_by_ordinal(world, fixed_today):
    unit = world["units"]["u1"]
    statement = owner_statement(unit, fixed_today)
    cancelled = [line.text for line in statement.lines if line.kind == "cancelled"]
    assert len(cancelled) == 2
    payments = Payment.objects.filter(unit=unit, is_cancelled=True).order_by("paid_on", "pk")
    for text, payment in zip(cancelled, payments, strict=True):
        assert text.startswith("Анулирано плащане – В брой")
        assert payment.receipt_number in text
        assert "Стоян" not in text
    assert cancelled[0] != cancelled[1]


def test_amounts_two_decimals_euro():
    assert eur(D("12.5")) == "12,50 €"
    assert eur(D("0")) == "0,00 €"


def test_every_owner_url_is_in_permission_matrix(world):
    names = [
        pattern.name
        for pattern in get_resolver("apps.accounts.urls").url_patterns
        if pattern.name and (pattern.name.startswith("owner_") or pattern.name == "my_units")
    ]
    covered = {"my_units", "owner_unit", "owner_statement_print", "owner_receipt"}
    covered.add("owner_building_report")
    assert set(names) == covered


def test_privacy_page_and_links(client, world):
    response = client.get("/privacy/")
    assert response.status_code == 200
    assert "юридическа проверка" in response.content.decode()
    assert "/privacy/" in client.get("/accounts/login/").content.decode()
    login(client, world["accounts"]["a"])
    assert "/privacy/" in client.get("/accounts/profile/").content.decode()


def test_owner_pages_have_no_script_tag_except_print(client, world):
    login(client, world["accounts"]["a"])
    for name, url in page_urls(world).items():
        assert "<script" not in client.get(url).content.decode(), name


@pytest.mark.parametrize(
    "name", ["my_units", "owner_unit", "owner_building_report", "profile", "password_change"]
)
def test_owner_pages_use_site_css_and_menu(client, world, name):
    login(client, world["accounts"]["a"])
    urls = page_urls(world) | {
        "profile": reverse("accounts:profile"),
        "password_change": reverse("accounts:password_change"),
    }
    content = client.get(urls[name]).content.decode()
    assert "css/site.css" in content and 'aria-current="page"' in content


@pytest.mark.parametrize("name", ["owner_statement_print", "owner_receipt"])
def test_print_pages_have_no_menu(client, world, name):
    login(client, world["accounts"]["a"])
    content = client.get(page_urls(world)[name]).content.decode()
    assert "site.css" not in content and 'class="menu"' not in content
