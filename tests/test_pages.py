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
