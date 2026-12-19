from django.templatetags.static import static


def admin_css(request) -> str:
    """Resolved per request: `static()` must not run while settings are imported."""
    return static("adminui/admin.css")
