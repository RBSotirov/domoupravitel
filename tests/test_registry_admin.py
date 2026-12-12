import base64
from datetime import date

import pytest
from django.urls import reverse

from apps.registry.forms import OccupancyInlineFormSet
from apps.registry.models import Occupancy, Unit

HEADER = "entrance,number,floor,kind,area_m2,ideal_share_pct,residents_count\n"
GOOD = HEADER + "А,1,1,apartment,50,60,0\nА,2,1,apartment,50,40,0\n"


def import_url(building):
    return reverse("admin:registry_building_import_units", args=[building.pk])


def upload(text):
    from django.core.files.uploadedfile import SimpleUploadedFile

    return SimpleUploadedFile("units.csv", text.encode("utf-8"), content_type="text/csv")


@pytest.mark.parametrize("model", ["building", "entrance", "unit", "person", "occupancy"])
def test_admin_pages_ok(admin_client, building, entrance, make_unit, make_person, model):
    unit, person = make_unit(), make_person()
    obj = {
        "building": building,
        "entrance": entrance,
        "unit": unit,
        "person": person,
        "occupancy": Occupancy.objects.create(
            unit=unit, person=person, role="owner", valid_from=date(2026, 1, 1)
        ),
    }[model]
    assert admin_client.get(reverse(f"admin:registry_{model}_changelist")).status_code == 200
    assert admin_client.get(reverse(f"admin:registry_{model}_add")).status_code == 200
    change_url = reverse(f"admin:registry_{model}_change", args=[obj.pk])
    assert admin_client.get(change_url).status_code == 200


def test_building_changelist_shows_share_column(admin_client, building, make_unit):
    make_unit("100.0000")
    response = admin_client.get(reverse("admin:registry_building_changelist"))
    assert "Идеални части" in response.content.decode()
    assert "100.0000 % ✓" in response.content.decode()


def test_import_button_on_building_page(admin_client, building):
    url = reverse("admin:registry_building_change", args=[building.pk])
    assert import_url(building) in admin_client.get(url).content.decode()


def test_import_view_get_renders_form(admin_client, building):
    assert admin_client.get(import_url(building)).status_code == 200


def test_import_view_anonymous_redirects(client, building):
    response = client.get(import_url(building))
    assert response.status_code == 302 and "/admin/login/" in response.url


def test_import_view_redirects_non_staff(client, building, django_user_model):
    user = django_user_model.objects.create_user("plain", password="x")
    client.force_login(user)
    response = client.get(import_url(building))
    assert response.status_code == 302 and "/admin/login/" in response.url


def test_import_view_staff_without_perms_403(client, building, django_user_model):
    user = django_user_model.objects.create_user("staff", password="x", is_staff=True)
    client.force_login(user)
    assert client.get(import_url(building)).status_code == 403


def test_import_view_preview_does_not_write(admin_client, building, entrance):
    response = admin_client.post(
        import_url(building), {"action": "preview", "file": upload(GOOD)}
    )
    assert response.status_code == 200
    assert "Потвърди импорта" in response.content.decode()
    assert Unit.objects.count() == 0


def test_import_view_confirm_writes(admin_client, building, entrance):
    payload = base64.b64encode(GOOD.encode()).decode()
    response = admin_client.post(import_url(building), {"action": "confirm", "payload": payload})
    assert response.status_code == 302
    assert Unit.objects.count() == 2


def test_import_view_errors_shown_nothing_written(admin_client, building, entrance):
    bad = HEADER + "А,1,x,apartment,50,60,0\n"
    response = admin_client.post(import_url(building), {"action": "preview", "file": upload(bad)})
    assert "floor" in response.content.decode()
    assert Unit.objects.count() == 0


def test_import_view_confirm_revalidates(admin_client, building, entrance):
    blank_entrance = HEADER + ",1,1,apartment,50,100,0\n"
    payload = base64.b64encode(blank_entrance.encode()).decode()
    entrance.delete()
    building.entrances.create(name="Б")
    building.entrances.create(name="В")
    response = admin_client.post(import_url(building), {"action": "confirm", "payload": payload})
    assert response.status_code == 200
    assert Unit.objects.count() == 0


def test_inline_formset_rejects_overlapping_new_rows(make_unit, make_person):
    from django.forms import inlineformset_factory

    unit, person = make_unit(), make_person()
    factory = inlineformset_factory(
        Unit,
        Occupancy,
        formset=OccupancyInlineFormSet,
        fields=("person", "role", "valid_from", "valid_to"),
        extra=2,
    )
    data = {
        "occupancies-TOTAL_FORMS": "2",
        "occupancies-INITIAL_FORMS": "0",
        "occupancies-0-person": person.pk,
        "occupancies-0-role": "owner",
        "occupancies-0-valid_from": "2026-01-01",
        "occupancies-1-person": person.pk,
        "occupancies-1-role": "owner",
        "occupancies-1-valid_from": "2026-06-01",
    }
    formset = factory(data, instance=unit)
    assert not formset.is_valid()
    assert "застъпват" in str(formset.non_form_errors())
