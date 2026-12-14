from datetime import date
from decimal import Decimal

import pytest
from django.core.management import call_command
from django.urls import reverse

from apps.billing.models import Charge, Period
from apps.registry.models import Building, Entrance, Unit

D = Decimal


@pytest.fixture
def sample(building, make_unit, make_charge_type, make_fund):
    fund = make_fund(min_monthly_per_unit=D("50.00"))
    unit = make_unit()
    charge_type = make_charge_type(fund=fund)
    period = Period.objects.create(year=2027, month=1)
    charge = Charge.objects.create(
        unit=unit,
        period=period,
        charge_type=charge_type,
        amount=D("10.00"),
        due_date=date(2027, 1, 10),
        basis="тест",
    )
    return {"fund": fund, "chargetype": charge_type, "period": period, "charge": charge}


@pytest.mark.parametrize("model", ["fund", "chargetype", "period", "charge"])
def test_admin_pages_ok(admin_client, sample, model):
    assert admin_client.get(reverse(f"admin:billing_{model}_changelist")).status_code == 200
    if model != "charge":
        assert admin_client.get(reverse(f"admin:billing_{model}_add")).status_code == 200
    change_url = reverse(f"admin:billing_{model}_change", args=[sample[model].pk])
    assert admin_client.get(change_url).status_code == 200


def test_admin_index_lists_billing(admin_client):
    assert "Такси и задължения" in admin_client.get(reverse("admin:index")).content.decode()


def test_billing_system_checks_clean(db):
    call_command("check")


def test_charge_admin_readonly(admin_client, sample):
    assert admin_client.get(reverse("admin:billing_charge_add")).status_code == 403
    delete_url = reverse("admin:billing_charge_delete", args=[sample["charge"].pk])
    assert admin_client.get(delete_url).status_code == 403
    changelist = admin_client.get(reverse("admin:billing_charge_changelist"))
    assert "delete_selected" not in changelist.content.decode()


def test_fund_admin_min_warning_shown(admin_client, sample):
    fund = sample["fund"]
    changelist = admin_client.get(reverse("admin:billing_fund_changelist"))
    assert "⚠" in changelist.content.decode()
    data = {"building": fund.building_id, "name": fund.name, "is_active": "on"}
    data["min_monthly_per_unit"] = "50.00"
    response = admin_client.post(
        reverse("admin:billing_fund_change", args=[fund.pk]), data, follow=True
    )
    assert response.status_code == 200
    assert "под минималната" in response.content.decode()


def chargetype_post(building, fund, **overrides):
    data = {
        "building": building.pk,
        "name": "Нов вид",
        "fund": fund.pk,
        "is_active": "on",
        "frequency": "monthly",
        "amount_mode": "rate",
        "method": "per_unit",
        "amount": "10.00",
        "scope": "all",
        "valid_from": "2027-01-01",
        "due_day": "10",
    }
    data.update(overrides)
    return data


@pytest.mark.parametrize(
    "overrides, field",
    [
        ({"scope": "all", "excluded_units": "{unit}"}, "exclusion_reason"),
        ({"scope": "manual"}, "units"),
        ({"scope": "manual", "units": "{foreign}"}, "units"),
    ],
)
def test_chargetype_form_m2m_rules(admin_client, building, make_unit, make_fund, overrides, field):
    unit = make_unit()
    other = Building.objects.create(name="Друг блок", address="ул. Друга 2")
    foreign = Unit.objects.create(
        entrance=Entrance.objects.create(building=other, name="А"),
        number="1",
        floor=1,
        kind="apartment",
        area_m2=D("50.00"),
        ideal_share_pct=D("1.0000"),
    )
    overrides = {
        k: v.format(unit=unit.pk, foreign=foreign.pk) if isinstance(v, str) else v
        for k, v in overrides.items()
    }
    data = chargetype_post(building, make_fund(), **overrides)
    response = admin_client.post(reverse("admin:billing_chargetype_add"), data)
    assert response.status_code == 200
    assert field in response.context["adminform"].form.errors


def test_chargetype_add_ok(admin_client, building, make_fund):
    data = chargetype_post(building, make_fund())
    response = admin_client.post(reverse("admin:billing_chargetype_add"), data)
    assert response.status_code == 302


def allocation_url(charge_type):
    return reverse("admin:billing_chargetype_allocation", args=[charge_type.pk])


def test_allocation_preview_ok_and_no_writes(admin_client, sample):
    response = admin_client.get(allocation_url(sample["chargetype"]), {"month": "2027-03"})
    assert response.status_code == 200
    body = response.content.decode()
    assert "Дължимо през 03.2027" in body
    assert "10.00" in body
    assert Charge.objects.count() == 1
    assert Period.objects.count() == 1


def test_allocation_preview_shows_calc_error(admin_client, make_charge_type, make_unit):
    make_unit(residents_count=0)
    ct = make_charge_type(amount_mode="total", method="per_resident", amount=D("50.00"))
    response = admin_client.get(allocation_url(ct))
    assert response.status_code == 200
    assert "errornote" in response.content.decode()


def test_allocation_preview_bad_month(admin_client, sample):
    response = admin_client.get(allocation_url(sample["chargetype"]), {"month": "oops"})
    assert response.status_code == 200
    assert "YYYY-MM" in response.content.decode()


def test_period_close_open_actions(admin_client, sample):
    period = sample["period"]
    url = reverse("admin:billing_period_changelist")
    admin_client.post(url, {"action": "close_periods", "_selected_action": [period.pk]})
    period.refresh_from_db()
    assert period.is_closed
    admin_client.post(url, {"action": "open_periods", "_selected_action": [period.pk]})
    period.refresh_from_db()
    assert not period.is_closed


def generate_url():
    return reverse("admin:billing_period_generate")


@pytest.fixture
def ready(building, make_unit, make_charge_type):
    make_unit()
    make_charge_type()


def preview(client, building, month="2027-02"):
    return client.post(
        generate_url(), {"action": "preview", "building": building.pk, "month": month}
    )


def confirm(client, building, fingerprint, month="2027-02"):
    return client.post(
        generate_url(),
        {"action": "confirm", "building": building.pk, "month": month, "fingerprint": fingerprint},
    )


def test_generate_page_get_ok(admin_client, ready):
    assert admin_client.get(generate_url()).status_code == 200


def test_generate_page_preview_no_writes(admin_client, building, ready):
    response = preview(admin_client, building)
    assert response.status_code == 200
    assert "Потвърди и запиши" in response.content.decode()
    assert Charge.objects.count() == 0
    assert Period.objects.count() == 0


def test_generate_page_confirm_creates_and_redirects(admin_client, building, ready):
    fingerprint = preview(admin_client, building).context["result"].fingerprint
    response = confirm(admin_client, building, fingerprint)
    period = Period.objects.get(year=2027, month=2)
    assert response.status_code == 302
    assert response.url.endswith(f"?period__id__exact={period.pk}")
    assert Charge.objects.count() == 1


def test_generate_page_stale_preview(admin_client, building, ready, make_unit):
    fingerprint = preview(admin_client, building).context["result"].fingerprint
    make_unit()
    response = confirm(admin_client, building, fingerprint)
    assert response.status_code == 200
    assert "Данните са се променили" in response.content.decode()
    assert Charge.objects.count() == 0


def test_generate_page_closed_period_error(admin_client, building, ready):
    Period.objects.create(year=2027, month=2, is_closed=True)
    response = preview(admin_client, building)
    assert response.status_code == 200
    assert "затворен" in response.content.decode()
    assert Charge.objects.count() == 0


@pytest.mark.parametrize("view", ["generate", "allocation"])
def test_billing_views_anonymous_redirect(client, sample, view):
    url = generate_url() if view == "generate" else allocation_url(sample["chargetype"])
    response = client.get(url)
    assert response.status_code == 302 and "/admin/login/" in response.url


@pytest.mark.parametrize("view", ["generate", "allocation"])
def test_billing_views_staff_without_perms_403(client, sample, django_user_model, otp_login, view):
    user = django_user_model.objects.create_user("staff", password="x", is_staff=True)
    otp_login(client, user)
    url = generate_url() if view == "generate" else allocation_url(sample["chargetype"])
    assert client.get(url).status_code == 403
