import re

import pytest
from django.test import Client
from django.urls import reverse

from apps.adminui.navigation import sidebar

from .test_admin_ui import sidebar_request

OWNER_HEADINGS = [
    "Покана и първи вход",
    "Вход и 2FA",
    "Забравена парола",
    "Моите обекти",
    "Извлечение и разписки",
    "Обяви и ремонти",
    "Сигнали",
    "Профил",
    "Какво да направя при проблем",
]
ADMIN_HEADINGS = [
    "Първи вход и табло",
    "Начално въвеждане",
    "Всеки месец",
    "Собственици",
    "Обяви, ремонти и сигнали",
    "Изходящи писма",
    "Чести въпроси",
]


@pytest.fixture
def owner_client(client, make_person, make_owner_account):
    client.force_login(
        make_owner_account(make_person()).user,
        backend="apps.accounts.backends.UsernameOrEmailBackend",
    )
    return client


@pytest.mark.django_db
def test_owner_help_is_public(client):
    response = client.get("/help/")
    content = response.content.decode()
    assert response.status_code == 200
    assert "css/site.css" in content
    assert "window.print()" in content
    for heading in OWNER_HEADINGS:
        assert f"<h2>{heading}</h2>" in content
    anchors = set(re.findall(r'href="#([^"]+)"', content))
    assert len(anchors) == len(OWNER_HEADINGS)
    assert all(f'id="{name}"' in content for name in anchors)
    assert reverse("accounts:help") in client.get("/accounts/login/").content.decode()


def test_owner_help_for_owner_has_menu_link(owner_client):
    response = owner_client.get("/help/")
    assert response.status_code == 200
    content = response.content.decode()
    assert f'href="{reverse("accounts:help")}"' in content
    assert 'aria-current="page">Помощ' in content
    assert reverse("accounts:help") in owner_client.get("/my/").content.decode()


def test_admin_help_for_staff(admin_client):
    response = admin_client.get(reverse("admin_help"))
    content = response.content.decode()
    assert response.status_code == 200
    assert 'class="adminui-breadcrumbs"' in content
    assert "window.print()" in content
    for heading in ADMIN_HEADINGS:
        assert f"<h2>{heading}</h2>" in content


def test_admin_help_denied_for_anonymous(db):
    assert Client().get(reverse("admin_help")).status_code == 302


def test_admin_help_denied_for_owner(owner_client):
    assert owner_client.get(reverse("admin_help")).status_code == 403


def test_admin_nav_has_help(admin_user, db):
    groups = sidebar(sidebar_request(admin_user))
    items = {i["title"]: i["link"] for g in groups for i in g["items"]}
    assert groups[-1]["items"][0]["title"] == "Помощ"
    assert items["Помощ"] == reverse("admin_help")
