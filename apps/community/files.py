from pathlib import Path

from django.http import FileResponse, Http404

INLINE_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png"}


def serve_upload(field_file, *, download_name: str) -> FileResponse:
    """Serve an upload after the caller has checked the rights; never via MEDIA_URL."""
    # TODO: X-Accel-Redirect / Caddy internal при повече трафик.
    try:
        handle = field_file.open("rb")
    except (FileNotFoundError, ValueError, OSError):
        raise Http404("Няма такъв файл.") from None
    suffix = Path(field_file.name).suffix.lower()
    inline_type = INLINE_TYPES.get(suffix)
    if inline_type is not None:
        response = FileResponse(
            handle, filename=f"{download_name}{suffix}", content_type=inline_type
        )
    else:
        response = FileResponse(
            handle,
            as_attachment=True,
            filename=f"{download_name}{suffix}",
            content_type="application/pdf" if suffix == ".pdf" else "application/octet-stream",
        )
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    return response
