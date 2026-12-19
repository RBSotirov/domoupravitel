from datetime import date, datetime, timedelta

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from apps.community.models import Issue, IssueStatusChange, Repair
from apps.registry.models import Building, Entrance

BACKEND = "apps.accounts.backends.UsernameOrEmailBackend"
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 8
PDF = b"%PDF-1.4 test"

pytestmark = pytest.mark.usefixtures("fixed_today")


@pytest.fixture
def world(set_now, building, make_person, make_owner_account, make_unit, own, django_user_model):
    now = set_now(datetime(2027, 6, 30, 12, 0))
    other = Building.objects.create(name="Втори блок", address="ул. Втора 2")
    other_entrance = Entrance.objects.create(building=other, name="В")
    people = {key: make_person(full_name=f"Собственик {key.upper()}") for key in "abc"}
    accounts = {key: make_owner_account(people[key]) for key in "abc"}
    units = {
        "a": make_unit(),
        "b": make_unit(),
        "c": make_unit(entrance=other_entrance),
    }
    for key in "abc":
        own(units[key], people[key])
    author = django_user_model.objects.create_user(
        "author", password="x", is_staff=True, first_name="Автор", last_name="Авторов"
    )
    return {
        "now": now,
        "building": building,
        "other": other,
        "accounts": accounts,
        "users": {key: accounts[key].user for key in "abc"},
        "units": units,
        "author": author,
    }


def login(client, world, key="a"):
    client.force_login(world["users"][key], backend=BACKEND)


@pytest.fixture
def data(world, make_announcement, make_repair, make_issue, settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    now, day = world["now"], timedelta(days=1)
    building, other = world["building"], world["other"]
    items = {
        "announcement": make_announcement(
            published_at=now - day,
            attachment=SimpleUploadedFile("a.pdf", PDF),
            created_by=world["author"],
        ),
        "draft": make_announcement(title="Чернова"),
        "expired": make_announcement(
            title="Изтекла",
            published_at=now - 2 * day,
            expires_at=now - day,
            attachment=SimpleUploadedFile("e.pdf", PDF),
        ),
        "foreign_announcement": make_announcement(
            building=other, title="Чужда обява", published_at=now - day
        ),
        "repair": make_repair(
            building=building, created_by=world["author"], contractor="Фирма Тайна"
        ),
        "private_repair": make_repair(building=building, title="Скрит", is_public=False),
        "foreign_repair": make_repair(building=other, title="Чужд ремонт"),
        "issue": make_issue(
            submitted_by=world["users"]["a"],
            unit=world["units"]["a"],
            photo=SimpleUploadedFile("p.png", PNG),
            staff_note="тайна бележка",
            public_reply="Ще го оправим.",
        ),
        "neighbour_issue": make_issue(
            title="Сигнал на съседа",
            submitted_by=world["users"]["b"],
            unit=world["units"]["b"],
            photo=SimpleUploadedFile("q.png", PNG),
        ),
    }
    return items


def url(name, obj=None):
    return reverse(f"community:{name}", args=[obj.pk] if obj is not None else [])


OWN_PAGES = [
    ("announcement_detail", "announcement"),
    ("announcement_attachment", "announcement"),
    ("repair_detail", "repair"),
    ("issue_detail", "issue"),
    ("issue_photo", "issue"),
]
FOREIGN_PAGES = [
    ("announcement_detail", "foreign_announcement"),
    ("announcement_detail", "draft"),
    ("announcement_detail", "expired"),
    ("announcement_attachment", "expired"),
    ("announcement_attachment", "draft"),
    ("repair_detail", "foreign_repair"),
    ("repair_detail", "private_repair"),
    ("issue_detail", "neighbour_issue"),
    ("issue_photo", "neighbour_issue"),
]
LISTS = ["announcements", "repairs", "issues", "issue_new"]


@pytest.mark.parametrize(("name", "key"), OWN_PAGES)
def test_own_200(client, world, data, name, key):
    login(client, world)
    assert client.get(url(name, data[key])).status_code == 200


@pytest.mark.parametrize("name", LISTS)
def test_lists_200(client, world, data, name):
    login(client, world)
    assert client.get(url(name)).status_code == 200


@pytest.mark.parametrize(("name", "key"), FOREIGN_PAGES)
def test_foreign_404(client, world, data, name, key):
    login(client, world)
    assert client.get(url(name, data[key])).status_code == 404


@pytest.mark.parametrize(("name", "key"), OWN_PAGES)
def test_anonymous_redirects_to_login(client, data, name, key):
    target = url(name, data[key])
    response = client.get(target)
    assert response.status_code == 302
    assert response.url == f"{reverse('accounts:login')}?next={target}"


@pytest.mark.parametrize("name", LISTS)
def test_lists_anonymous_redirect(client, name):
    assert client.get(url(name)).status_code == 302


def test_issue_new_without_units_explains(client, django_user_model):
    user = django_user_model.objects.create_user("lonely", password="x")
    client.force_login(user, backend=BACKEND)
    response = client.get(url("issue_new"))
    content = response.content.decode()
    assert response.status_code == 200
    assert "Към акаунта ви още няма свързан обект. Свържете се с домоуправителя." in content
    assert '<form method="post" enctype' not in content
    assert url("issue_new") not in client.get(url("issues")).content.decode()


def test_issue_new_post_without_units_creates_nothing(client, django_user_model):
    user = django_user_model.objects.create_user("lonely", password="x")
    client.force_login(user, backend=BACKEND)
    response = client.post(url("issue_new"), {"title": "Теч", "description": "Капе"})
    assert response.status_code == 200
    assert not Issue.objects.exists()


def test_issue_new_with_unit_shows_form_and_link(client, world):
    login(client, world)
    assert '<form method="post" enctype' in client.get(url("issue_new")).content.decode()
    assert url("issue_new") in client.get(url("issues")).content.decode()


def test_lists_filter_by_owned_buildings(client, world, data):
    login(client, world)
    announcements = client.get(url("announcements")).content.decode()
    assert data["announcement"].title in announcements
    for hidden in ("Чужда обява", "Чернова", "Изтекла"):
        assert hidden not in announcements
    repairs = client.get(url("repairs")).content.decode()
    assert data["repair"].title in repairs
    assert "Чужд ремонт" not in repairs and "Скрит" not in repairs


def test_issue_list_only_own(client, world, data):
    login(client, world)
    content = client.get(url("issues")).content.decode()
    assert data["issue"].title in content and "Сигнал на съседа" not in content


def test_pinned_announcements_first(client, world, make_announcement):
    now = world["now"]
    make_announcement(title="Обикновена", published_at=now - timedelta(hours=1))
    make_announcement(title="Закачена", published_at=now - timedelta(days=3), is_pinned=True)
    login(client, world)
    content = client.get(url("announcements")).content.decode()
    assert content.index("Закачена") < content.index("Обикновена")


def test_no_foreign_names_or_staff_note(client, world, data):
    login(client, world)
    details = [url(n, data[k]) for n, k in OWN_PAGES if "attachment" not in n and "photo" not in n]
    secrets = ("Автор", "Собственик B", "Сигнал на съседа", "тайна бележка", "Фирма Тайна")
    for page in [url(n) for n in LISTS] + details:
        content = client.get(page).content.decode()
        for secret in secrets:
            assert secret not in content, f"{secret} leaked on {page}"


def test_repair_history_hides_internal_notes(client, world, data):
    from apps.community.services import save_repair

    repair = data["repair"]
    repair.status = Repair.Status.APPROVED
    save_repair(repair, user=world["author"], note="вътрешна забележка", created=False)
    login(client, world)
    content = client.get(url("repair_detail", repair)).content.decode()
    assert "вътрешна забележка" not in content and "Автор" not in content
    assert "предложен → одобрен" in content


def test_issue_form_offers_only_own_units(client, world, data):
    login(client, world)
    form = client.get(url("issue_new")).context["form"]
    assert list(form.fields["unit"].queryset) == [world["units"]["a"]]


def issue_data(**overrides):
    return {"location": "асансьор", "title": "Не работи", "description": "Спрял е.", **overrides}


def test_issue_post_creates_with_derived_building(client, world):
    login(client, world)
    unit = world["units"]["a"]
    response = client.post(url("issue_new"), issue_data(unit=unit.pk))
    issue = Issue.objects.get()
    assert response.status_code == 302 and response.url == url("issue_detail", issue)
    assert issue.building == unit.entrance.building and issue.submitted_by == world["users"]["a"]
    assert IssueStatusChange.objects.get(issue=issue).to_status == "new"
    assert "Сигналът е изпратен." in client.get(response.url).content.decode()


def test_issue_foreign_unit_post_refused(client, world):
    login(client, world)
    response = client.post(url("issue_new"), issue_data(unit=world["units"]["c"].pk))
    assert response.status_code == 200 and response.context["form"].errors.get("unit")
    assert not Issue.objects.exists()


def test_issue_bad_upload_refused(client, world, settings, tmp_path, monkeypatch):
    settings.MEDIA_ROOT = tmp_path
    login(client, world)
    unit = world["units"]["a"].pk
    for upload in (
        SimpleUploadedFile("x.pdf", PDF),
        SimpleUploadedFile("x.png", b"not a png"),
    ):
        response = client.post(url("issue_new"), issue_data(unit=unit, photo=upload))
        assert response.status_code == 200 and response.context["form"].errors.get("photo")
    monkeypatch.setattr("apps.expenses.models.MAX_DOCUMENT_BYTES", 10)
    response = client.post(
        url("issue_new"), issue_data(unit=unit, photo=SimpleUploadedFile("x.png", PNG))
    )
    assert response.status_code == 200 and response.context["form"].errors.get("photo")
    assert not Issue.objects.exists()


def test_issue_with_photo_saved_with_random_name(client, world, settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    login(client, world)
    photo = SimpleUploadedFile("Иван-Тестов.PNG", PNG)
    client.post(url("issue_new"), issue_data(unit=world["units"]["a"].pk, photo=photo))
    name = Issue.objects.get().photo.name
    assert name.startswith("community/issues/") and name.endswith(".png")
    assert "Иван" not in name


def test_common_part_requires_building_when_multiple(client, world, own, make_unit, make_person):
    # "a" owns a second unit in another building, so the building must be chosen.
    second = make_unit(entrance=Entrance.objects.get(building=world["other"]))
    own(second, world["accounts"]["a"].person)
    login(client, world)
    response = client.post(url("issue_new"), issue_data())
    assert response.status_code == 200 and response.context["form"].errors.get("building")
    response = client.post(url("issue_new"), issue_data(building=world["other"].pk))
    assert response.status_code == 302
    assert Issue.objects.get().building == world["other"] and Issue.objects.get().unit is None


def test_common_part_single_building_autofilled(client, world):
    login(client, world)
    assert client.post(url("issue_new"), issue_data()).status_code == 302
    assert Issue.objects.get().building == world["building"]


def test_common_part_foreign_building_refused(client, world):
    login(client, world)
    response = client.post(url("issue_new"), issue_data(building=world["other"].pk))
    assert response.status_code == 200 and not Issue.objects.exists()


def test_owner_text_escaped(client, world, data):
    issue = data["issue"]
    issue.title = "<script>alert(1)</script>"
    issue.description = "<b>x</b>\nвтори ред"
    issue.save()
    login(client, world)
    content = client.get(url("issue_detail", issue)).content.decode()
    assert "<script>alert(1)</script>" not in content and "&lt;script&gt;" in content
    assert "<b>x</b>" not in content and "&lt;b&gt;x&lt;/b&gt;<br>" in content


def test_owner_sees_new_status_and_reply(client, world, data, django_user_model):
    from apps.community.services import save_issue_status

    issue = data["issue"]
    issue.status = Issue.Status.RESOLVED
    save_issue_status(issue, user=world["author"], note="вътрешно")
    login(client, world)
    content = client.get(url("issue_detail", issue)).content.decode()
    assert "решен" in content and "Ще го оправим." in content
    assert "Ще го оправим." in client.get(url("issues")).content.decode()
    assert "нов → решен" in content and "вътрешно" not in content


def test_menu_has_links(client, world):
    login(client, world)
    content = client.get(reverse("accounts:my_units")).content.decode()
    for name in ("announcements", "repairs", "issues"):
        assert f'href="{url(name)}"' in content


def test_issue_repair_link_only_if_public(client, world, data):
    issue = data["issue"]
    issue.repair = data["private_repair"]
    issue.save()
    login(client, world)
    assert "Свързан ремонт" not in client.get(url("issue_detail", issue)).content.decode()
    issue.repair = data["repair"]
    issue.save()
    content = client.get(url("issue_detail", issue)).content.decode()
    assert "Свързан ремонт" in content and url("repair_detail", data["repair"]) in content


def test_attachment_pdf_is_download_and_image_inline(client, world, data, make_announcement):
    login(client, world)
    pdf = client.get(url("announcement_attachment", data["announcement"]))
    assert pdf["Content-Type"] == "application/pdf" and "attachment" in pdf["Content-Disposition"]
    assert pdf["X-Content-Type-Options"] == "nosniff"
    photo = client.get(url("issue_photo", data["issue"]))
    assert photo["Content-Type"] == "image/png"
    assert "attachment" not in photo["Content-Disposition"]
    assert "no-store" in photo["Cache-Control"]
    bare = make_announcement(title="Без файл", published_at=world["now"])
    assert client.get(url("announcement_attachment", bare)).status_code == 404


def test_owner_keeps_own_issue_after_ownership_ends(client, world, data):
    from apps.registry.models import Occupancy

    Occupancy.objects.filter(unit=world["units"]["a"]).update(valid_to=date(2027, 6, 1))
    login(client, world)
    assert client.get(url("issue_detail", data["issue"])).status_code == 200
    response = client.get(url("issue_new"))
    assert response.status_code == 200
    assert "Към акаунта ви още няма свързан обект" in response.content.decode()


@pytest.mark.parametrize("name", ["announcements", "repairs", "issues", "issue_new"])
def test_community_pages_use_site_css(client, world, name):
    login(client, world)
    assert "css/site.css" in client.get(url(name)).content.decode()


@pytest.mark.parametrize("name", ["announcement", "repair", "issue"])
def test_community_detail_pages_use_site_css(client, world, data, name):
    login(client, world)
    content = client.get(url(f"{name}_detail", data[name])).content.decode()
    assert "css/site.css" in content
