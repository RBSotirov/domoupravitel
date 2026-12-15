from django.core.mail.backends.base import BaseEmailBackend

from .config import EmailConfigError


class EmailNotConfigured(EmailConfigError):
    def __init__(self):
        super().__init__("no_smtp")


class DisabledEmailBackend(BaseEmailBackend):
    """Used while SMTP is not configured: it never opens a connection."""

    def send_messages(self, email_messages):
        raise EmailNotConfigured
