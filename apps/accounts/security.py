import logging

from django.conf import settings
from django.contrib.auth.signals import user_logged_in, user_login_failed

from .backends import find_user

logger = logging.getLogger("apps.accounts.auth")


def client_ip(request) -> str:
    count = settings.ACCOUNTS_TRUSTED_PROXY_COUNT
    if count > 0:
        forwarded = [
            part.strip()
            for part in request.META.get("HTTP_X_FORWARDED_FOR", "").split(",")
            if part.strip()
        ]
        if len(forwarded) >= count:
            return forwarded[-count]
    return request.META.get("REMOTE_ADDR", "")


def axes_username(request, credentials) -> str | None:
    raw = (credentials or {}).get("username")
    if raw is None and request is not None:
        raw = request.POST.get("username")
    if raw is None:
        return None
    user = find_user(raw)
    if user is not None:
        return user.get_username()
    return raw.strip().lower()


def _log_login(sender, request, user, **kwargs):
    logger.info(
        "event=login_success username=%s client_ip=%s",
        user.get_username(),
        client_ip(request) if request is not None else "",
    )


def _log_failure(sender, credentials, request=None, **kwargs):
    logger.warning(
        "event=login_failed username=%s client_ip=%s",
        (credentials or {}).get("username", ""),
        client_ip(request) if request is not None else "",
    )


def connect_signals() -> None:
    user_logged_in.connect(_log_login, dispatch_uid="accounts_log_login")
    user_login_failed.connect(_log_failure, dispatch_uid="accounts_log_login_failed")
