import pytest


def test_index_ok(client):
    response = client.get("/")
    content = response.content.decode()
    assert response.status_code == 200
    assert "Домоуправител" in content
    assert 'lang="bg"' in content
    assert 'name="viewport"' in content
    assert "<script" not in content


@pytest.mark.django_db
def test_admin_login_page_reachable(client):
    response = client.get("/admin/login/")
    assert response.status_code == 302
    assert response["Location"] == "/accounts/login/"


@pytest.mark.django_db
def test_login_page_has_privacy_link(client):
    response = client.get("/accounts/login/")
    assert response.status_code == 200
    assert "/privacy/" in response.content.decode()


@pytest.mark.django_db
@pytest.mark.parametrize(
    "path",
    [
        "/",
        "/accounts/login/",
        "/accounts/password/forgot/",
        "/privacy/",
        "/accounts/reset/",
        "/accounts/invite/",
    ],
)
def test_public_pages_use_site_css(client, path):
    response = client.get(path, follow=True)
    assert response.status_code == 200
    assert "css/site.css" in response.content.decode()


@pytest.mark.django_db
def test_csrf_failure_page_is_bulgarian_and_styled():
    from django.test import Client

    response = Client(enforce_csrf_checks=True).post("/accounts/login/", {})
    content = response.content.decode()
    assert response.status_code == 403
    assert "Сесията е изтекла" in content
    assert "css/site.css" in content


@pytest.mark.django_db
def test_404_is_bulgarian_and_styled(client, settings):
    settings.DEBUG = False
    response = client.get("/няма-такава-страница/")
    content = response.content.decode()
    assert response.status_code == 404
    assert "Страницата не е намерена" in content
    assert "css/site.css" in content
    assert "Not Found" not in content
