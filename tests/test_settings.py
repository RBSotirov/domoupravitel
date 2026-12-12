from pathlib import Path

import pytest
from django.core.exceptions import ImproperlyConfigured

KEY = {"DJANGO_SECRET_KEY": "k"}


def test_missing_secret_key_with_debug_off_raises(load_settings):
    with pytest.raises(ImproperlyConfigured):
        load_settings({})


def test_empty_secret_key_with_debug_off_raises(load_settings):
    with pytest.raises(ImproperlyConfigured):
        load_settings({"DJANGO_SECRET_KEY": "  "})


def test_debug_on_without_secret_key_uses_dev_key(load_settings):
    settings = load_settings({"DJANGO_DEBUG": "1"})
    assert settings.DEBUG is True
    assert settings.SECRET_KEY


@pytest.mark.parametrize("value", ["0", "false", ""])
def test_debug_parsing_defaults_off(load_settings, value):
    assert load_settings({**KEY, "DJANGO_DEBUG": value}).DEBUG is False


def test_allowed_hosts_and_csrf_origins_are_comma_separated(load_settings):
    raw = " a.example.org , b.example.org,"
    settings = load_settings(
        {**KEY, "DJANGO_ALLOWED_HOSTS": raw, "DJANGO_CSRF_TRUSTED_ORIGINS": raw}
    )
    assert settings.ALLOWED_HOSTS == ["a.example.org", "b.example.org"]
    assert settings.CSRF_TRUSTED_ORIGINS == ["a.example.org", "b.example.org"]


def test_sqlite_when_postgres_host_missing(load_settings):
    db = load_settings(KEY).DATABASES["default"]
    assert db["ENGINE"] == "django.db.backends.sqlite3"


def test_postgres_when_postgres_host_set(load_settings):
    db = load_settings(
        {
            **KEY,
            "POSTGRES_HOST": "db",
            "POSTGRES_DB": "d",
            "POSTGRES_USER": "u",
            "POSTGRES_PASSWORD": "p",
        }
    ).DATABASES["default"]
    assert db["ENGINE"] == "django.db.backends.postgresql"
    assert (db["NAME"], db["USER"], db["PASSWORD"], db["HOST"]) == ("d", "u", "p", "db")
    assert db["PORT"] == "5432"
    assert db["CONN_MAX_AGE"] == 60


def test_security_flags_when_debug_off(load_settings):
    settings = load_settings(KEY)
    assert settings.SECURE_PROXY_SSL_HEADER == ("HTTP_X_FORWARDED_PROTO", "https")
    assert settings.SESSION_COOKIE_SECURE is True
    assert settings.CSRF_COOKIE_SECURE is True
    assert settings.SECURE_CONTENT_TYPE_NOSNIFF is True
    assert settings.X_FRAME_OPTIONS == "DENY"
    assert settings.SECURE_SSL_REDIRECT is False
    assert settings.SECURE_HSTS_SECONDS == 0


def test_hsts_and_ssl_redirect_from_env(load_settings):
    settings = load_settings(
        {
            **KEY,
            "DJANGO_SECURE_HSTS_SECONDS": "31536000",
            "DJANGO_SECURE_SSL_REDIRECT": "1",
        }
    )
    assert settings.SECURE_HSTS_SECONDS == 31536000
    assert settings.SECURE_SSL_REDIRECT is True
    assert r"^healthz$" in settings.SECURE_REDIRECT_EXEMPT


def test_locale_and_timezone(load_settings):
    settings = load_settings(KEY)
    assert settings.LANGUAGE_CODE == "bg"
    assert settings.TIME_ZONE == "Europe/Sofia"
    assert settings.USE_TZ is True


def test_media_root_from_env_and_default(load_settings):
    assert load_settings(KEY).MEDIA_ROOT == Path("/app/media")
    assert load_settings({**KEY, "DJANGO_MEDIA_ROOT": "/data/m"}).MEDIA_ROOT == Path("/data/m")


def test_invalid_int_env_raises(load_settings):
    with pytest.raises(ImproperlyConfigured) as exc:
        load_settings({**KEY, "DJANGO_SECURE_HSTS_SECONDS": "abc"})
    assert "abc" not in str(exc.value)
