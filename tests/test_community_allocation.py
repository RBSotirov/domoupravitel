from datetime import date
from decimal import Decimal

import pytest
from django.urls import reverse

from apps.billing.models import Charge, ChargeType, Period
from apps.billing.services import PeriodClosedError, PreviewStaleError, generate_charges
from apps.community import services
from apps.community.models import Repair
from apps.community.services import AllocationParams
from apps.payments.balances import unit_statement

pytestmark = pytest.mark.usefixtures("fixed_today")

D = Decimal


@pytest.fixture
def units(make_unit):
    return [make_unit() for _ in range(3)]


@pytest.fixture
def repair(make_repair, units):
    return make_repair(status=Repair.Status.APPROVED, estimated_cost=D("1000.00"))


@pytest.fixture
def user(django_user_model):
    return django_user_model.objects.create_user("treasurer", password="x", is_staff=True)


def make_params(**overrides):
    data = {
        "amount": D("1000.00"),
        "method": "equal",
        "scope": "all",
        "entrance_id": None,
        "kinds": (),
        "min_floor": None,
        "unit_ids": (),
        "excluded_unit_ids": (),
        "exclusion_reason": "",
        "year": 2027,
        "month": 6,
        "due_date": date(2027, 7, 10),
    }
    return AllocationParams(**{**data, **overrides})


def counts():
    return ChargeType.objects.count(), Charge.objects.count(), Period.objects.count()


def test_preview_writes_nothing(repair):
    before = counts()
    preview = services.preview_repair_allocation(repair, make_params())
    assert preview.ok and counts() == before
    repair.refresh_from_db()
    assert repair.charge_type is None


def test_preview_shows_lines_total_and_rounding_diff(repair):
    preview = services.preview_repair_allocation(repair, make_params())
    assert sorted(ln.amount for ln in preview.lines) == [D("333.33"), D("333.33"), D("333.34")]
    assert preview.total == D("1000.00") and preview.rounding_diff == D("0.00")
    assert preview.amount == D("1000.00")


def test_fingerprint_stable_across_previews(repair):
    first = services.preview_repair_allocation(repair, make_params())
    second = services.preview_repair_allocation(repair, make_params())
    assert first.fingerprint == second.fingerprint


def test_confirm_creates_one_type_and_preview_charges(repair, user):
    preview = services.preview_repair_allocation(repair, make_params())
    result = services.confirm_repair_allocation(
        repair.pk, make_params(), user=user, expected_fingerprint=preview.fingerprint
    )
    charge_type = result.charge_type
    assert ChargeType.objects.filter(frequency="once").count() == 1
    assert charge_type.fund == repair.fund and charge_type.amount_mode == "total"
    assert f"Ремонт №{repair.pk}" in charge_type.note
    assert reverse("admin:community_repair_change", args=[repair.pk]) in charge_type.note
    stored = {c.unit_id: c.amount for c in Charge.objects.filter(charge_type=charge_type)}
    assert stored == {ln.unit_id: ln.amount for ln in preview.lines}
    repair.refresh_from_db()
    assert repair.charge_type == charge_type
    assert result.created == 3


def test_charges_sum_equals_amount(repair, user):
    preview = services.preview_repair_allocation(repair, make_params(amount=D("100.01")))
    result = services.confirm_repair_allocation(
        repair.pk,
        make_params(amount=D("100.01")),
        user=user,
        expected_fingerprint=preview.fingerprint,
    )
    assert result.total == D("100.01")


def test_second_allocation_refused(repair, user):
    preview = services.preview_repair_allocation(repair, make_params())
    services.confirm_repair_allocation(
        repair.pk, make_params(), user=user, expected_fingerprint=preview.fingerprint
    )
    repair.refresh_from_db()
    before = counts()
    with pytest.raises(services.RepairAllocationError):
        services.preview_repair_allocation(repair, make_params())
    with pytest.raises(services.RepairAllocationError):
        services.confirm_repair_allocation(
            repair.pk, make_params(), user=user, expected_fingerprint=preview.fingerprint
        )
    assert counts() == before


def test_closed_period_refused(repair, user):
    Period.objects.create(year=2027, month=6, is_closed=True)
    with pytest.raises(PeriodClosedError):
        services.preview_repair_allocation(repair, make_params())
    with pytest.raises(PeriodClosedError):
        services.confirm_repair_allocation(
            repair.pk, make_params(), user=user, expected_fingerprint="x"
        )
    assert not ChargeType.objects.exists() and not Charge.objects.exists()


def test_stale_preview_refused_and_rolled_back(repair, user, make_unit):
    preview = services.preview_repair_allocation(repair, make_params())
    make_unit()
    before = counts()
    with pytest.raises(PreviewStaleError):
        services.confirm_repair_allocation(
            repair.pk, make_params(), user=user, expected_fingerprint=preview.fingerprint
        )
    assert counts() == before
    repair.refresh_from_db()
    assert repair.charge_type is None


def test_changed_params_refused_as_stale(repair, user):
    preview = services.preview_repair_allocation(repair, make_params())
    with pytest.raises(PreviewStaleError):
        services.confirm_repair_allocation(
            repair.pk,
            make_params(amount=D("900.00")),
            user=user,
            expected_fingerprint=preview.fingerprint,
        )
    assert not Charge.objects.exists()


def test_other_types_pending_refused(repair, user, make_charge_type):
    make_charge_type(fund=repair.fund, valid_from=date(2027, 1, 1))
    before = counts()
    preview = services.preview_repair_allocation(repair, make_params())
    message = "Първо начислете редовните задължения за месец 06.2027 (Начисляване)"
    assert not preview.ok and any(message in e for e in preview.errors)
    with pytest.raises(services.RepairAllocationError, match="Първо начислете"):
        services.confirm_repair_allocation(
            repair.pk, make_params(), user=user, expected_fingerprint=preview.fingerprint
        )
    assert counts()[:2] == before[:2]


def test_other_types_already_charged_ok(repair, user, make_charge_type, building):
    make_charge_type(fund=repair.fund, valid_from=date(2027, 1, 1))
    generate_charges(building, Period(year=2027, month=6), dry_run=False)
    regular = Charge.objects.count()
    preview = services.preview_repair_allocation(repair, make_params())
    assert preview.ok
    services.confirm_repair_allocation(
        repair.pk, make_params(), user=user, expected_fingerprint=preview.fingerprint
    )
    assert Charge.objects.count() == regular + 3


@pytest.mark.parametrize("status", ["proposed", "cancelled"])
def test_proposed_or_cancelled_repair_refused(repair, status):
    repair.status = status
    with pytest.raises(services.RepairAllocationError, match="одобрен, текущ или завършен"):
        services.preview_repair_allocation(repair, make_params())


def test_manual_scope_and_exclusions_validated(repair, units, user):
    with pytest.raises(services.RepairAllocationError):
        services.preview_repair_allocation(repair, make_params(scope="manual"))
    with pytest.raises(services.RepairAllocationError):
        services.preview_repair_allocation(repair, make_params(unit_ids=(units[0].pk,)))
    with pytest.raises(services.RepairAllocationError, match="причина"):
        services.preview_repair_allocation(repair, make_params(excluded_unit_ids=(units[0].pk,)))
    manual = make_params(scope="manual", unit_ids=(units[0].pk, units[1].pk))
    preview = services.preview_repair_allocation(repair, manual)
    assert {ln.unit_id for ln in preview.lines} == {units[0].pk, units[1].pk}
    excluded = make_params(excluded_unit_ids=(units[2].pk,), exclusion_reason="няма достъп")
    preview = services.preview_repair_allocation(repair, excluded)
    assert {ln.unit_id for ln in preview.lines} == {units[0].pk, units[1].pk}
    assert sum(ln.amount for ln in preview.lines) == D("1000.00")


def test_foreign_unit_refused(repair, make_unit):
    from apps.registry.models import Building, Entrance

    other = Building.objects.create(name="Друг блок", address="ул. Друга 2")
    entrance = Entrance.objects.create(building=other, name="В")
    foreign = make_unit(entrance=entrance)
    with pytest.raises(services.RepairAllocationError):
        services.preview_repair_allocation(
            repair, make_params(scope="manual", unit_ids=(foreign.pk,))
        )


def form_data(**overrides):
    data = {
        "amount": "1000.00",
        "method": "equal",
        "scope": "all",
        "month": "2027-06",
        "due_date": "2027-07-10",
        "exclusion_reason": "",
    }
    return {**data, **overrides}


def test_admin_allocate_defaults_on_get(admin_client, repair):
    response = admin_client.get(reverse("admin:community_repair_allocate", args=[repair.pk]))
    assert response.status_code == 200
    assert response.context["form"].initial["amount"] == D("1000.00")


def test_admin_allocate_proposed_shows_error_without_form(admin_client, make_repair):
    proposed = make_repair()
    response = admin_client.get(reverse("admin:community_repair_allocate", args=[proposed.pk]))
    assert "Разпределя се само одобрен" in response.content.decode()
    assert response.context["form"] is None


def test_admin_preview_then_confirm_flow(admin_client, repair, units, fixed_today):
    url = reverse("admin:community_repair_allocate", args=[repair.pk])
    before = counts()
    preview = admin_client.post(url, {**form_data(), "action": "preview"})
    assert preview.status_code == 200 and counts() == before
    shown = preview.context["preview"]
    assert shown.ok and "Потвърди" in preview.content.decode()
    hidden = {name: value for name, value in preview.context["hidden"]}
    confirm = {**hidden, "fingerprint": shown.fingerprint, "action": "confirm"}
    response = admin_client.post(url, confirm, follow=True)
    assert "Създадени задължения: 3 за 06.2027, общо 1000.00 €." in response.content.decode()
    repair.refresh_from_db()
    assert repair.charge_type_id is not None
    statement = unit_statement(units[0], date(2027, 7, 15), fixed_today)
    charges = [line.debit for line in statement.lines if line.kind == "charge"]
    assert charges and charges[0] in (D("333.33"), D("333.34"))


def test_admin_confirm_stale_shows_preview_again(admin_client, repair, make_unit):
    url = reverse("admin:community_repair_allocate", args=[repair.pk])
    shown = admin_client.post(url, {**form_data(), "action": "preview"}).context["preview"]
    make_unit()
    response = admin_client.post(
        url, {**form_data(), "action": "confirm", "fingerprint": shown.fingerprint}
    )
    assert "Данните са се променили" in response.content.decode()
    assert not Charge.objects.exists()


def test_admin_second_allocation_refused(admin_client, repair, user):
    preview = services.preview_repair_allocation(repair, make_params())
    services.confirm_repair_allocation(
        repair.pk, make_params(), user=user, expected_fingerprint=preview.fingerprint
    )
    url = reverse("admin:community_repair_allocate", args=[repair.pk])
    response = admin_client.post(url, {**form_data(), "action": "preview"})
    assert "вече е разпределен" in response.content.decode()
    assert response.context["form"] is None


def test_allocate_selected_requires_exactly_one(admin_client, repair, make_repair):
    url = reverse("admin:community_repair_changelist")
    one = admin_client.post(url, {"action": "allocate_selected", "_selected_action": [repair.pk]})
    assert one.status_code == 302
    assert one.url == reverse("admin:community_repair_allocate", args=[repair.pk])
    other = make_repair()
    two = admin_client.post(
        url,
        {"action": "allocate_selected", "_selected_action": [repair.pk, other.pk]},
        follow=True,
    )
    assert "Изберете точно един ремонт." in two.content.decode()
