import runpy
from datetime import timedelta
from pathlib import Path

from apps.accounts.logredact import RedactingGunicornLogger, redact_token_path

ROOT = Path(__file__).resolve().parent.parent


def test_redact_token_path():
    assert redact_token_path("/accounts/invite/abc_DEF-123/") == "/accounts/invite/[redacted]/"
    assert redact_token_path("/accounts/reset/abc") == "/accounts/reset/[redacted]"
    assert redact_token_path("/accounts/invite/abc/?x=1") == "/accounts/invite/[redacted]/?x=1"
    assert redact_token_path("/accounts/invite/") == "/accounts/invite/"
    assert redact_token_path("/my/units/1/") == "/my/units/1/"


def test_logger_access_redacts_raw_uri_and_path_info(monkeypatch):
    from gunicorn.config import Config

    cfg = Config()
    cfg.set("accesslog", "-")
    logger = RedactingGunicornLogger(cfg)
    seen = []

    class Resp:
        status = "302 Found"
        status_code = 302
        response_length = 0
        headers = []
        sent = 0

    class Req:
        headers = []
        method = "GET"

    environ = {
        "REQUEST_METHOD": "GET",
        "RAW_URI": "/accounts/invite/SECRETTOKEN/",
        "PATH_INFO": "/accounts/invite/SECRETTOKEN/",
        "QUERY_STRING": "",
        "SERVER_PROTOCOL": "HTTP/1.1",
        "REMOTE_ADDR": "10.0.0.1",
    }
    monkeypatch.setattr(
        logger.access_log, "info", lambda fmt, atoms, **kwargs: seen.append(fmt % atoms)
    )
    logger.access(Resp(), Req(), environ, timedelta(seconds=0))
    assert seen and all("SECRETTOKEN" not in line for line in seen)
    assert "[redacted]" in seen[0]
    assert environ["RAW_URI"].endswith("SECRETTOKEN/")


def test_gunicorn_conf_sets_logger_class():
    config = runpy.run_path(str(ROOT / "gunicorn.conf.py"))
    assert config["logger_class"] == "apps.accounts.logredact.RedactingGunicornLogger"
