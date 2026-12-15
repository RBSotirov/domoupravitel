"""Test-only email backends: no network code."""

import smtplib

from django.core.mail.backends.locmem import EmailBackend


class FailingBackend(EmailBackend):
    def send_messages(self, email_messages):
        raise smtplib.SMTPServerDisconnected("secret-password")


class FailingOpenBackend(EmailBackend):
    def open(self):
        raise OSError("secret-password")
