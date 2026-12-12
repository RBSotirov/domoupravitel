from unittest.mock import MagicMock, patch

import pytest
from django.db import OperationalError

ERROR_BODY = {"status": "error", "db": "error"}


@pytest.mark.django_db
def test_healthz_ok(client):
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "db": "ok"}
    assert "no-store" in response["Cache-Control"]


def test_healthz_db_error_returns_503(client):
    with patch("apps.core.views.connection") as connection:
        connection.cursor.side_effect = OperationalError("boom")
        response = client.get("/healthz")
    assert response.status_code == 503
    assert response.json() == ERROR_BODY
    assert b"boom" not in response.content


def test_healthz_error_from_execute_returns_503(client):
    with patch("apps.core.views.connection") as connection:
        cursor = MagicMock()
        cursor.execute.side_effect = OperationalError("boom")
        connection.cursor.return_value.__enter__.return_value = cursor
        response = client.get("/healthz")
    assert response.status_code == 503
    assert response.json() == ERROR_BODY
    assert b"boom" not in response.content


def test_healthz_rejects_post(client):
    assert client.post("/healthz").status_code == 405
