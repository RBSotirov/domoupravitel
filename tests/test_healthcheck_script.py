import importlib.util
import json
import urllib.error
from pathlib import Path
from unittest.mock import patch

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "docker" / "healthcheck.py"
spec = importlib.util.spec_from_file_location("_healthcheck_under_test", SCRIPT)
healthcheck = importlib.util.module_from_spec(spec)
spec.loader.exec_module(healthcheck)


class FakeResponse:
    def __init__(self, status, body):
        self.status = status
        self._body = json.dumps(body).encode()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return self._body


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, "localhost"),
        ("", "localhost"),
        ("*", "localhost"),
        (".example.org,x", "example.org"),
        (" dom.example.org , other", "dom.example.org"),
    ],
)
def test_pick_host(raw, expected):
    assert healthcheck.pick_host(raw) == expected


def test_main_returns_1_on_url_error():
    error = urllib.error.URLError("x")
    with patch.object(healthcheck.urllib.request, "urlopen", side_effect=error):
        assert healthcheck.main() == 1


def test_main_returns_0_on_ok_and_sends_host(monkeypatch):
    monkeypatch.setenv("DJANGO_ALLOWED_HOSTS", "dom.example.org,other")
    with patch.object(
        healthcheck.urllib.request,
        "urlopen",
        return_value=FakeResponse(200, {"status": "ok"}),
    ) as urlopen:
        assert healthcheck.main() == 0
    request = urlopen.call_args.args[0]
    assert request.get_header("Host") == "dom.example.org"
