import re
from datetime import date
from decimal import Decimal

import pytest
from django.contrib import admin
from django.contrib.auth.models import Permission
from django.test import RequestFactory
from django.urls import reverse
from django.utils.formats import localize

from apps.billing.models import Period
from apps.payments.models import Payment, PaymentAllocation
from apps.payments.services import cancel_payment
from apps.registry.models import Building, Occupancy

pytestmark = pytest.mark.usefixtures("fixed_today")

D = Decimal


def money(value) -> str:
    return localize(value)


@pytest.fixture
def sample(building, make_unit, make_person, make_charge, make_charge_type, make_payment):
    unit = make_unit()
    owner = make_person(full_name="Иван Тестов", phone="0888000000")
    Occupancy.objects.create(unit=unit, person=owner, role="owner", valid_from=date(2025, 1, 1))
    charge_type = make_charge_type(name="Поддръжка тест")
    make_charge(unit, (2026, 1), charge_type, D("100.00"), date(2026, 1, 10))
    make_charge(unit, (2026, 2), charge_type, D("12.34"), date(2026, 2, 10))
    payment = make_payment(
        unit, D("60.00"), date(2026, 1, 20), method="cash", payer=owner, note="Демо"
    )
    as_of = "2026-03-01"
    query = f"?building={building.pk}&as_of={as_of}"
    urls = {
        "changelist": reverse("admin:payments_payment_changelist"),
        "add": reverse("admin:payments_payment_add"),
        "change": reverse("admin:payments_payment_change", args=[payment.pk]),
        "dashboard": reverse("admin:payments_payment_dashboard")
        + f"?building={building.pk}&month=2026-02",
        "debtors": reverse("admin:payments_payment_debtors") + query,
        "debtors_print": reverse("admin:payments_payment_debtors_print") + query,
        "debtors_csv": reverse("admin:payments_payment_debtors_csv") + query,
        "balance": reverse("admin:payments_payment_balance") + f"?unit={unit.pk}&as_of={as_of}",
        "statement": reverse("admin:payments_payment_statement", args=[unit.pk])
        + f"?as_of={as_of}",
        "receipt": reverse("admin:payments_payment_receipt", args=[payment.pk]),
        "settings": reverse("admin:payments_receiptsettings_changelist"),
        "unit_due": reverse("admin:payments_payment_unit_due") + f"?unit={unit.pk}",
    }
    return {"unit": unit, "owner": owner, "payment": payment, "urls": urls}


PAGES = [
    "changelist",
    "add",
    "change",
    "dashboard",
    "debtors",
    "debtors_print",
    "debtors_csv",
    "balance",
    "statement",
    "receipt",
    "settings",
    "unit_due",
]


@pytest.mark.parametrize("page", PAGES)
def test_admin_pages_ok(admin_client, sample, page):
    assert admin_client.get(sample["urls"][page]).status_code == 200


@pytest.mark.parametrize("page", PAGES)
def test_pages_anonymous_redirect(client, sample, page):
    response = client.get(sample["urls"][page])
    assert response.status_code == 302 and "/admin/login/" in response.url


@pytest.mark.parametrize("page", PAGES)
def test_pages_staff_no_perms_403(client, sample, django_user_model, otp_login, page):
    user = django_user_model.objects.create_user("staff", password="x", is_staff=True)
    otp_login(client, user)
    assert client.get(sample["urls"][page]).status_code == 403


def test_payment_no_delete_admin(admin_client, admin_user, sample):
    url = reverse("admin:payments_payment_delete", args=[sample["payment"].pk])
    assert admin_client.get(url).status_code == 403
    request = RequestFactory().get("/")
    request.user = admin_user
    assert "delete_selected" not in admin.site._registry[Payment].get_actions(request)


def test_payment_change_post_forbidden(admin_client, sample):
    response = admin_client.post(sample["urls"]["change"], {"amount": "1.00"})
    assert response.status_code == 403
    assert Payment.objects.get().amount == D("60.00")


def test_add_form_defaults(admin_client, sample, building, fixed_today):
    response = admin_client.get(sample["urls"]["add"] + f"?unit={sample['unit'].pk}")
    initial = response.context["adminform"].form.initial
    assert initial["paid_on"] == fixed_today
    assert initial["method"] == "cash"
    assert initial["unit"] == sample["unit"].pk
    assert initial["building"] == building.pk
    content = response.content.decode()
    assert "payments/payment_form.js" in content
    assert f'data-unit-due-url="{reverse("admin:payments_payment_unit_due")}"' in content


def test_add_form_accepts_inactive_unit(admin_client, make_unit):
    unit = make_unit(is_active=False)
    response = admin_client.get(reverse("admin:payments_payment_add") + f"?unit={unit.pk}")
    assert response.context["adminform"].form.initial["unit"] == unit.pk


def test_staff_view_only_sees_allocations(client, sample, django_user_model, otp_login):
    user = django_user_model.objects.create_user("viewer", password="x", is_staff=True)
    user.user_permissions.add(Permission.objects.get(codename="view_payment"))
    otp_login(client, user)
    response = client.get(sample["urls"]["change"])
    assert response.status_code == 200
    assert "Поддръжка тест" in response.content.decode()
    listing = client.get(sample["urls"]["changelist"]).content.decode()
    assert 'value="cancel_payments"' not in listing


def test_unit_due_endpoint(admin_client, sample):
    data = admin_client.get(sample["urls"]["unit_due"]).json()
    # charged 112.34 (both periods are counted today), paid 60.00 -> due 52.34, advance 0.00
    assert data == {"due": "52.34", "advance": "0.00", "overdue": "52.34"}
    base = reverse("admin:payments_payment_unit_due")
    assert admin_client.get(base + "?unit=999999").status_code == 400
    assert admin_client.get(base + "?unit=abc").status_code == 400
    assert admin_client.get(base).status_code == 400


def test_add_redirects_to_detail_with_coverage(admin_client, sample, building):
    data = {
        "building": building.pk,
        "unit": sample["unit"].pk,
        "paid_on": "2026-02-05",
        "amount": "100.00",
        "method": "cash",
        "payer_name": "Иван Тестов",
        "reference": "",
        "note": "",
    }
    response = admin_client.post(sample["urls"]["add"], data)
    new = Payment.objects.get(amount=D("100.00"))
    assert response.status_code == 302
    assert response.url == reverse("admin:payments_payment_change", args=[new.pk])
    page = admin_client.get(response.url).content.decode()
    assert "Плащането е записано" in page
    assert "Поддръжка тест" in page
    assert new.receipt_number == "2026-0002"
    assert reverse("admin:payments_payment_receipt", args=[new.pk]) in page
    assert PaymentAllocation.objects.filter(payment=new).count() == 2


@pytest.mark.parametrize("case", ["closed", "other_building"])
def test_admin_add_form_errors(admin_client, sample, building, case):
    data = {
        "building": building.pk,
        "unit": sample["unit"].pk,
        "paid_on": "2026-02-05",
        "amount": "10.00",
        "method": "bank",
    }
    if case == "closed":
        Period.objects.update_or_create(year=2026, month=2, defaults={"is_closed": True})
    else:
        data["building"] = Building.objects.create(name="Друг блок", address="ул. Друга 2").pk
    response = admin_client.post(sample["urls"]["add"], data)
    assert response.status_code == 200
    assert response.context["adminform"].form.errors
    assert Payment.objects.count() == 1


def test_cancel_action(admin_client, sample):
    url = sample["urls"]["changelist"]
    pk = sample["payment"].pk
    action = {"action": "cancel_payments", "_selected_action": [pk]}
    page = admin_client.post(url, action)
    assert page.status_code == 200 and "Причина за анулиране" in page.content.decode()
    assert not Payment.objects.get().is_cancelled
    empty = admin_client.post(url, {**action, "apply": "1", "reason": ""})
    assert empty.status_code == 200 and not Payment.objects.get().is_cancelled
    done = admin_client.post(url, {**action, "apply": "1", "reason": "грешка"})
    assert done.status_code == 302
    payment = Payment.objects.get()
    assert payment.is_cancelled and payment.cancel_reason == "грешка"
    assert not PaymentAllocation.objects.exists()


def test_debtors_page_and_csv(admin_client, sample):
    page = admin_client.get(sample["urls"]["debtors"]).content.decode()
    assert "Въведи плащане" in page and "Извлечение" in page
    assert f"?unit={sample['unit'].pk}" in page
    response = admin_client.get(sample["urls"]["debtors_csv"])
    assert response["Content-Disposition"] == 'attachment; filename="dlazhnitsi-2026-03-01.csv"'
    text = response.content.decode("utf-8")
    assert text.startswith("\ufeffОбект;Собственици;Просрочена сума;Най-стар падеж;")
    lines = text.splitlines()
    # charged 112.34, paid 60.00 -> overdue 52.34 since 10.01.2026 (50 days to 01.03.2026)
    assert lines[1] == f"{sample['unit']};Иван Тестов;52,34;10.01.2026;50"
    assert lines[-1] == "Общо;;52,34;;"


def test_receipt_page(admin_client, sample):
    page = admin_client.get(sample["urls"]["receipt"]).content.decode()
    assert "2026-0001" in page
    assert money(D("60.00")) in page
    assert "Поддръжка тест" in page
    assert "Иван Тестов" in page
    assert "0888000000" not in page and "test1@example.com" not in page
    assert "<script" not in page


def test_cancelled_receipt_marked(admin_client, sample):
    cancel_payment(sample["payment"], user=None, reason="грешка")
    page = admin_client.get(sample["urls"]["receipt"]).content.decode()
    assert "АНУЛИРАНА" in page and "грешка" in page


def test_receipt_404_for_bank_payment(admin_client, sample, make_payment):
    bank = make_payment(sample["unit"], D("5.00"), date(2026, 2, 1), method="bank")
    url = reverse("admin:payments_payment_receipt", args=[bank.pk])
    assert admin_client.get(url).status_code == 404


def test_statement_page_only_unit(admin_client, sample, make_unit, make_charge, make_charge_type):
    other = make_unit()
    make_charge(other, (2026, 1), make_charge_type(name="Чужд вид"), D("5.00"), date(2026, 1, 10))
    page = admin_client.get(sample["urls"]["statement"]).content.decode()
    assert "чл. 38 ЗУЕС" in page and "Чужд вид" not in page
    assert money(D("112.34")) in page
    assert re.search(r"генерирана на\s+\d{2}\.\d{2}\.\d{4}", page)


def test_report_pages_bad_params(admin_client, sample):
    base = "/admin/payments/payment/"
    ok = [
        base + "debtors/?building=999&as_of=zz",
        base + "dashboard/?building=abc&month=nope",
        base + "balance/?unit=999&as_of=zz",
        base + f"balance/{sample['unit'].pk}/print/?as_of=garbage",
    ]
    for url in ok:
        assert admin_client.get(url).status_code == 200
    for url in (base + "debtors/print/?building=999", base + "debtors/csv/?as_of=zz"):
        assert admin_client.get(url).status_code == 302
    assert admin_client.get(base + "balance/999999/print/").status_code == 404


def test_admin_index_links(admin_client, sample):
    page = admin_client.get(reverse("admin:index")).content.decode()
    assert reverse("admin:payments_payment_dashboard") in page


def test_dashboard_links_reports(admin_client, sample, building):
    page = admin_client.get(sample["urls"]["dashboard"]).content.decode()
    assert "Платено за задълженията на месеца" in page
    assert "Общо постъпления през месеца" in page
    assert reverse("admin:expenses_expense_monthly_report") in page
    assert reverse("admin:expenses_expense_cash_book") in page
