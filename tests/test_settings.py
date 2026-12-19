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


def test_axes_and_otp_configured(load_settings):
    settings = load_settings(KEY)
    for app in ("django_otp", "django_otp.plugins.otp_totp", "axes", "apps.accounts"):
        assert app in settings.INSTALLED_APPS
    assert settings.INSTALLED_APPS.index("apps.accounts") > settings.INSTALLED_APPS.index(
        "apps.registry"
    )
    middleware = settings.MIDDLEWARE
    auth = middleware.index("django.contrib.auth.middleware.AuthenticationMiddleware")
    assert middleware[auth + 1] == "django_otp.middleware.OTPMiddleware"
    assert middleware[auth + 2] == "apps.accounts.middleware.AdminAccessMiddleware"
    assert middleware[-1] == "axes.middleware.AxesMiddleware"
    assert settings.AUTHENTICATION_BACKENDS == [
        "axes.backends.AxesStandaloneBackend",
        "apps.accounts.backends.UsernameOrEmailBackend",
    ]
    assert settings.AXES_FAILURE_LIMIT == 5
    assert settings.AXES_COOLOFF_TIME.total_seconds() == 15 * 60


def test_invitation_ttl_env(load_settings):
    assert load_settings(KEY).ACCOUNTS_INVITATION_TTL_DAYS == 7
    settings = load_settings({**KEY, "DJANGO_ACCOUNTS_INVITATION_TTL_DAYS": "3"})
    assert settings.ACCOUNTS_INVITATION_TTL_DAYS == 3


def test_trusted_proxy_count_env_default_0(load_settings):
    assert load_settings(KEY).ACCOUNTS_TRUSTED_PROXY_COUNT == 0
    settings = load_settings({**KEY, "DJANGO_TRUSTED_PROXY_COUNT": "1"})
    assert settings.ACCOUNTS_TRUSTED_PROXY_COUNT == 1


def test_login_urls(load_settings):
    settings = load_settings(KEY)
    assert settings.LOGIN_URL == "accounts:login"
    assert settings.LOGIN_REDIRECT_URL == "accounts:my_units"
    assert settings.LOGOUT_REDIRECT_URL == "accounts:login"


def test_email_defaults_safe(load_settings):
    settings = load_settings({**KEY})
    assert settings.EMAIL_HOST == ""
    assert settings.EMAIL_TIMEOUT == 10
    assert settings.PUBLIC_URL == ""
    assert settings.NOTIFICATIONS_EMAIL_CONFIGURED is False


@pytest.mark.parametrize(
    ("env", "backend"),
    [
        ({"DJANGO_DEBUG": "1"}, "django.core.mail.backends.console.EmailBackend"),
        ({}, "apps.notifications.backends.DisabledEmailBackend"),
        (
            {"EMAIL_HOST": "smtp.example.com", "DJANGO_DEFAULT_FROM_EMAIL": "a@example.com"},
            "django.core.mail.backends.smtp.EmailBackend",
        ),
        # A host without a sender address is not "configured".
        (
            {"EMAIL_HOST": "smtp.example.com"},
            "apps.notifications.backends.DisabledEmailBackend",
        ),
    ],
)
def test_email_backend_selection(load_settings, env, backend):
    assert load_settings({**KEY, **env}).EMAIL_BACKEND == backend


def test_tls_and_ssl_conflict(load_settings):
    with pytest.raises(ImproperlyConfigured):
        load_settings({**KEY, "EMAIL_USE_TLS": "1", "EMAIL_USE_SSL": "1"})


def test_public_url_normalised_and_validated(load_settings):
    settings = load_settings({**KEY, "DJANGO_PUBLIC_URL": " https://app.example.com/ "})
    assert settings.PUBLIC_URL == "https://app.example.com"
    with pytest.raises(ImproperlyConfigured):
        load_settings({**KEY, "DJANGO_PUBLIC_URL": "app.example.com"})


def test_unfold_before_admin(load_settings):
    apps = load_settings(KEY).INSTALLED_APPS
    assert apps.index("unfold") < apps.index("django.contrib.admin")
    assert "apps.adminui" in apps


def test_unfold_settings_import_safe(load_settings):
    from django.utils.module_loading import import_string

    unfold = load_settings(KEY).UNFOLD
    assert unfold["SITE_TITLE"] == "Домоуправител"
    assert unfold["SITE_HEADER"] == "Домоуправител"
    dotted = [
        unfold["SIDEBAR"]["navigation"],
        unfold["DASHBOARD_CALLBACK"],
        unfold["STYLES"][0],
    ]
    assert all(isinstance(path, str) for path in dotted)
    assert all(callable(import_string(path)) for path in dotted)
