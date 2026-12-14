import uuid
from pathlib import Path

from django.utils import timezone


def _path(folder: str, filename: str) -> str:
    # The original name is dropped: an owner's photo name may hold personal data.
    suffix = Path(filename).suffix.lower()
    return f"community/{folder}/{timezone.localdate():%Y/%m}/{uuid.uuid4().hex}{suffix}"


def announcement_path(instance, filename: str) -> str:
    return _path("announcements", filename)


def issue_photo_path(instance, filename: str) -> str:
    return _path("issues", filename)
