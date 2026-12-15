import re
from dataclasses import dataclass

from django.conf import settings
from django.template import TemplateDoesNotExist
from django.template.loader import render_to_string
from django.utils import translation

SUBJECT_MAX = 255


@dataclass(frozen=True)
class RenderedEmail:
    subject: str
    body: str
    html: str


def render_email(name: str, context: dict) -> RenderedEmail:
    with translation.override(settings.LANGUAGE_CODE):
        subject = render_to_string(f"emails/{name}/subject.txt", context)
        body = render_to_string(f"emails/{name}/body.txt", context)
        try:
            html = render_to_string(f"emails/{name}/body.html", context)
        except TemplateDoesNotExist:
            html = ""
    subject = re.sub(r"\s+", " ", subject).strip()[:SUBJECT_MAX]
    return RenderedEmail(subject=subject, body=body.strip() + "\n", html=html)
