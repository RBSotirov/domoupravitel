from pathlib import Path

from django.core.exceptions import ValidationError

SIGNATURES = {
    ".pdf": (b"%PDF-",),
    ".jpg": (b"\xff\xd8\xff",),
    ".jpeg": (b"\xff\xd8\xff",),
    ".png": (b"\x89PNG\r\n\x1a\n",),
}


def validate_upload_signature(file) -> None:
    """The first bytes must match the extension: images are served inline."""
    expected = SIGNATURES.get(Path(file.name or "").suffix.lower())
    if expected is None:
        return
    try:
        position = file.tell()
    except (AttributeError, OSError, ValueError):
        position = None
    try:
        file.seek(0)
        head = file.read(16)
    finally:
        if position is not None:
            file.seek(position)
    if not any(head.startswith(sig) for sig in expected):
        raise ValidationError("Съдържанието на файла не отговаря на разширението.")
