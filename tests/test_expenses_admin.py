import os
from datetime import date
from decimal import Decimal

import pytest
from django.contrib import admin
from django.core.files.base import ContentFile
from django.test import RequestFactory
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import localize

from apps.billing.models import Fund, Period
from apps.expenses.models import (
    Expense,
    ExpenseCategory,
    FundOpeningBalance,
    ReportSettings,
)
from apps.registry.models import Building, Occupancy

pytestmark = pytest.mark.usefixtures("fixed_today")

D = Decimal


def money(value) -> str:
    return localize(value)


@pytest.fixture
def sample(
    building, make_unit, make_person, make_charge, make_charge_type, make_payment, make_expense
):
    unit = make_unit()
    owner = make_person(full_name="Иван Тестов", email="ivan.owner@example.com")
    Occupancy.objects.create(unit=unit, person=owner, role="owner", valid_from=date(2025, 1, 1))
    charge_type = make_charge_type(name="Поддръжка тест")
    fund = charge_type.fund
    make_charge(unit, (2026, 1), charge_type, D("100.00"), date(2026, 1, 10))
    FundOpeningBalance.objects.create(fund=fund, as_of=date(2026, 1, 1), amount=D("500.00"))
    make_payment(unit, D("60.00"), date(2026, 1, 20), payer_name="Платец Тестов")
    category = ExpenseCategory.objects.create(name="Ток тест")
    expense = make_expense(
        fund,
        D("40.00"),
        date(2026, 1, 15),
        category=category,
        supplier="Доставчик Тестов ООД",
        document_number="ФАК-1",
    )
    month = f"?building={building.pk}&month=2026-01"
    book = f"?building={building.pk}&date_from=2026-01-01&date_to=2026-01-31"
    urls = {
        "changelist": reverse("admin:expenses_expense_changelist"),
        "add": reverse("admin:expenses_expense_add"),
        "change": reverse("admin:expenses_expense_change", args=[expense.pk]),
        "monthly": reverse("admin:expenses_expense_monthly_report") + month,
        "monthly_print": reverse("admin:expenses_expense_monthly_print") + month,
        "monthly_csv": reverse("admin:expenses_expense_monthly_csv") + month,
        "entrance": reverse("admin:expenses_expense_entrance_report") + month,
        "cash_book": reverse("admin:expenses_expense_cash_book") + book,
        "cash_book_print": reverse("admin:expenses_expense_cash_book_print") + book,
        "cash_book_csv": reverse("admin:expenses_expense_cash_book_csv") + book,
        "categories": reverse("admin:expenses_expensecategory_changelist"),
        "openings": reverse("admin:expenses_fundopeningbalance_changelist"),
        "settings": reverse("admin:expenses_reportsettings_changelist"),
    }
    return {
        "unit": unit,
        "fund": fund,
        "expense": expense,
        "category": category,
        "urls": urls,
        "building": building,
    }


PAGES = [
    "changelist",
    "add",
    "change",
    "monthly",
    "monthly_print",
    "monthly_csv",
    "entrance",
    "cash_book",
    "cash_book_print",
    "cash_book_csv",
    "categories",
    "openings",
    "settings",
]


@pytest.mark.parametrize("page", PAGES)
def test_report_pages_ok(admin_client, sample, page):
    assert admin_client.get(sample["urls"][page]).status_code == 200


@pytest.mark.parametrize("page", PAGES)
def test_pages_anonymous_redirect(client, sample, page):
    response = client.get(sample["urls"][page])
    assert response.status_code == 302 and "/admin/login/" in response.url


@pytest.mark.parametrize("page", PAGES)
def test_report_pages_staff_no_perms_403(client, sample, django_user_model, otp_login, page):
    user = django_user_model.objects.create_user("staff", password="x", is_staff=True)
    otp_login(client, user)
    assert client.get(sample["urls"][page]).status_code == 403


def test_report_pages_bad_params(admin_client):
    base = "/admin/expenses/expense/reports/"
    for url in (
        base + "monthly/?building=999&month=nope",
        base + "cash-book/?building=abc&date_from=zz&date_to=zz",
        base + "cash-book/?building=1&date_from=2026-02-01&date_to=2026-01-01",
    ):
        assert admin_client.get(url).status_code == 200
    for url in (
        base + "monthly/print/?building=999",
        base + "monthly/csv/?month=zz",
        base + "monthly/entrance/",
        base + "cash-book/print/?date_from=zz",
        base + "cash-book/csv/",
    ):
        assert admin_client.get(url).status_code == 302


def test_admin_no_delete(admin_client, admin_user, sample):
    url = reverse("admin:expenses_expense_delete", args=[sample["expense"].pk])
    assert admin_client.get(url).status_code == 403
    request = RequestFactory().get("/")
    request.user = admin_user
    assert "delete_selected" not in admin.site._registry[Expense].get_actions(request)


def test_change_form_amount_readonly(admin_client, sample):
    page = admin_client.get(sample["urls"]["change"]).content.decode()
    assert 'name="amount"' not in page
    assert 'name="supplier"' in page
    response = admin_client.post(
        sample["urls"]["change"],
        {
            "supplier": "Нов доставчик",
            "description": "Тестов разход",
            "document_number": "",
            "amount": "999.00",
            "_save": "",
        },
    )
    assert response.status_code == 302
    expense = Expense.objects.get()
    assert expense.amount == D("40.00")
    assert expense.supplier == "Нов доставчик"


def test_cancelled_expense_is_read_only(admin_client, sample):
    expense = sample["expense"]
    expense.is_cancelled = True
    expense.cancelled_at = expense.created_at
    expense.cancel_reason = "грешка"
    expense.save()
    page = admin_client.get(sample["urls"]["change"]).content.decode()
    assert 'name="supplier"' not in page
    assert admin_client.post(sample["urls"]["change"], {"supplier": "x"}).status_code == 403


def test_expense_changelist_filters(admin_client, sample, make_expense):
    cancelled = make_expense(sample["fund"], D("5.00"), date(2026, 2, 3))
    cancelled.is_cancelled = True
    cancelled.cancelled_at = cancelled.created_at
    cancelled.cancel_reason = "грешка"
    cancelled.save()
    base = sample["urls"]["changelist"]

    def listed(query):
        return {e.pk for e in admin_client.get(base + query).context["cl"].result_list}

    assert listed("?spent_month=2026-01") == {sample["expense"].pk}
    assert listed("?spent_month=2026-02") == {cancelled.pk}
    assert listed("?is_cancelled__exact=1") == {cancelled.pk}
    assert listed("?spent_month=nope") == set()


def test_cancel_action_intermediate_and_apply(admin_client, sample):
    url = sample["urls"]["changelist"]
    action = {"action": "cancel_expenses", "_selected_action": [sample["expense"].pk]}
    page = admin_client.post(url, action)
    assert page.status_code == 200 and "Причина за анулиране" in page.content.decode()
    assert not Expense.objects.get().is_cancelled
    empty = admin_client.post(url, {**action, "apply": "1", "reason": ""})
    assert empty.status_code == 200 and not Expense.objects.get().is_cancelled
    done = admin_client.post(url, {**action, "apply": "1", "reason": "грешка"})
    assert done.status_code == 302
    expense = Expense.objects.get()
    assert expense.is_cancelled and expense.cancel_reason == "грешка"
    assert expense.amount == D("40.00")


def _add_data(sample, **extra):
    data = {
        "building": sample["building"].pk,
        "fund": sample["fund"].pk,
        "category": sample["category"].pk,
        "spent_on": "2026-02-05",
        "amount": "10.00",
        "method": "bank",
        "supplier": "Доставчик",
        "description": "Нов разход",
        "document_number": "",
    }
    return {**data, **extra}


def test_admin_add_shows_warning(admin_client, sample):
    # F balance on 2027-06-30: 500.00 + 60.00 - 40.00 = 520.00, so 600.00 makes it negative
    data = _add_data(sample, amount="600.00")
    response = admin_client.post(sample["urls"]["add"], data, follow=True)
    assert response.status_code == 200
    assert Expense.objects.count() == 2
    assert "отрицателно салдо" in response.content.decode()


def test_admin_add_ok_without_warning(admin_client, sample):
    response = admin_client.post(sample["urls"]["add"], _add_data(sample), follow=True)
    assert Expense.objects.count() == 2
    assert "отрицателно салдо" not in response.content.decode()


def test_admin_add_closed_period(admin_client, sample):
    Period.objects.update_or_create(year=2026, month=2, defaults={"is_closed": True})
    response = admin_client.post(sample["urls"]["add"], _add_data(sample))
    assert response.status_code == 200
    assert response.context["adminform"].form.errors
    assert Expense.objects.count() == 1


def test_admin_add_other_building_fund(admin_client, sample):
    other = Building.objects.create(name="Друг блок", address="ул. Друга 2")
    foreign = Fund.objects.create(building=other, name="Чужд фонд")
    response = admin_client.post(sample["urls"]["add"], _add_data(sample, fund=foreign.pk))
    assert response.status_code == 200
    assert Expense.objects.count() == 1


def test_monthly_csv(admin_client, sample):
    response = admin_client.get(sample["urls"]["monthly_csv"])
    assert response["Content-Type"].startswith("text/csv")
    text = response.content.decode("utf-8")
    assert text.startswith("\ufeff")
    lines = text.lstrip("\ufeff").splitlines()
    name = sample["fund"].name
    assert lines[0] == "Фонд;Салдо в началото;Въведено начално салдо;Събрано;Разходи;Салдо в края"
    assert lines[1] == f"{name};0,00;500,00;60,00;40,00;520,00"
    assert lines[2] == ";;;;Разход: Ток тест;40,00"
    assert lines[3] == "Неразпределени аванси;0,00;;;;0,00"
    assert lines[4] == "Общо;0,00;500,00;60,00;40,00;520,00"
    assert "mesechen-otchet-2026-01.csv" in response["Content-Disposition"]


def test_cash_book_csv(admin_client, sample):
    response = admin_client.get(sample["urls"]["cash_book_csv"])
    text = response.content.decode("utf-8")
    assert text.startswith("\ufeff")
    lines = text.lstrip("\ufeff").splitlines()
    assert lines[0] == "Дата;Вид;Документ;Обект/Доставчик;Фонд;Описание;Приход;Разход;Салдо"
    assert lines[1] == "Начално салдо;;;;;;;;0,00"
    assert lines[-1] == "Общо;;;;;;560,00;40,00;520,00"
    assert len(lines) == 6
    assert "kniga-prihodi-razhodi-2026-01-01-2026-01-31.csv" in response["Content-Disposition"]


def test_entrance_report_no_personal_data(admin_client, sample):
    page = admin_client.get(sample["urls"]["entrance"]).content.decode()
    assert sample["fund"].name in page
    for secret in (
        "Иван Тестов",
        "ivan.owner@example.com",
        "Платец Тестов",
        "Доставчик Тестов ООД",
        "ФАК-1",
        "Тестов разход",
    ):
        assert secret not in page
    assert "Домоуправител" in page


def test_entrance_report_debtor_units_toggle(admin_client, sample):
    unit_text = str(sample["unit"])
    off = admin_client.get(sample["urls"]["entrance"]).content.decode()
    assert "Обекти с просрочие" not in off and unit_text not in off
    ReportSettings.objects.create(building=sample["building"], show_debtor_units=True)
    on = admin_client.get(sample["urls"]["entrance"]).content.decode()
    assert "Обекти с просрочие" in on
    assert unit_text in on and money(D("40.00")) in on
    assert "Иван Тестов" not in on


@pytest.fixture
def with_document(sample, settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    expense = sample["expense"]
    expense.document_file.save("doc.pdf", ContentFile(b"%PDF-1.4 test"), save=True)
    return expense


def test_document_view_staff_ok(admin_client, with_document):
    response = admin_client.get(reverse("admin:expenses_expense_document", args=[with_document.pk]))
    assert response.status_code == 200
    assert response["Content-Type"] == "application/pdf"
    assert response["X-Content-Type-Options"] == "nosniff"
    assert response["Content-Disposition"].startswith("inline")
    assert b"".join(response.streaming_content) == b"%PDF-1.4 test"


def test_document_view_other_extension_is_attachment(admin_client, sample, settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    expense = sample["expense"]
    expense.document_file.save("note.txt", ContentFile(b"hello"), save=True)
    response = admin_client.get(reverse("admin:expenses_expense_document", args=[expense.pk]))
    assert response["Content-Type"] == "application/octet-stream"
    assert response["Content-Disposition"].startswith("attachment")
    assert response["X-Content-Type-Options"] == "nosniff"


def test_document_view_anonymous_redirect(client, with_document):
    response = client.get(reverse("admin:expenses_expense_document", args=[with_document.pk]))
    assert response.status_code == 302 and "/admin/login/" in response.url


def test_document_view_staff_no_perms_403(client, with_document, django_user_model, otp_login):
    user = django_user_model.objects.create_user("staff", password="x", is_staff=True)
    otp_login(client, user)
    response = client.get(reverse("admin:expenses_expense_document", args=[with_document.pk]))
    assert response.status_code == 403


def test_document_view_missing_404(admin_client, sample, with_document):
    url = reverse("admin:expenses_expense_document", args=[with_document.pk])
    os.remove(with_document.document_file.path)
    assert admin_client.get(url).status_code == 404
    no_file = reverse("admin:expenses_expense_document", args=[sample["expense"].pk])
    sample["expense"].document_file = ""
    sample["expense"].save()
    assert admin_client.get(no_file).status_code == 404
    missing = reverse("admin:expenses_expense_document", args=[99999])
    assert admin_client.get(missing).status_code == 404


def test_change_page_has_no_media_url(admin_client, with_document, sample):
    page = admin_client.get(sample["urls"]["change"]).content.decode()
    assert "/media/" not in page
    assert reverse("admin:expenses_expense_document", args=[with_document.pk]) in page


def test_cancelled_change_page_has_no_media_url(admin_client, with_document, sample):
    Expense.objects.filter(pk=with_document.pk).update(
        is_cancelled=True, cancelled_at=timezone.now(), cancel_reason="Грешка"
    )
    page = admin_client.get(sample["urls"]["change"]).content.decode()
    assert "/media/" not in page
    assert reverse("admin:expenses_expense_document", args=[with_document.pk]) in page


def test_admin_index_links_reports(admin_client, sample):
    page = admin_client.get(reverse("admin:index")).content.decode()
    assert reverse("admin:expenses_expense_monthly_report") in page
    assert reverse("admin:expenses_expense_cash_book") in page
    assert reverse("admin:expenses_expense_changelist") in page
