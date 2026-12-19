from django.contrib import admin
from django.template.response import TemplateResponse


def help_view(request):
    """The manager's guide: static text; `admin_view` limits it to active staff."""
    context = {
        **admin.site.each_context(request),
        "title": "Помощ",
        "page_title": "Ръководство за домоуправителя",
    }
    return TemplateResponse(request, "adminui/help.html", context)
