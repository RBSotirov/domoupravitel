from django.conf import settings

DISABLED_BACKEND = "apps.notifications.backends.DisabledEmailBackend"

MESSAGES = {
    "no_smtp": "Изпращането на писма не е настроено (EMAIL_HOST / DJANGO_DEFAULT_FROM_EMAIL).",
    "no_public_url": "Липсва DJANGO_PUBLIC_URL — писма с линкове не могат да се изпращат.",
}


class EmailConfigError(Exception):
    def __init__(self, code: str):
        self.code = code
        self.message = MESSAGES[code]
        super().__init__(self.message)


def sending_available() -> bool:
    return settings.EMAIL_BACKEND != DISABLED_BACKEND


def public_url() -> str:
    return settings.PUBLIC_URL


def absolute_url(path: str) -> str:
    base = public_url()
    if not base:
        raise EmailConfigError("no_public_url")
    return base + path


def require_link_sending() -> None:
    if not sending_available():
        raise EmailConfigError("no_smtp")
    if not public_url():
        raise EmailConfigError("no_public_url")
