from django.views.generic import TemplateView


class PrivacyView(TemplateView):
    template_name = "accounts/privacy.html"


class HelpView(TemplateView):
    """The owners' guide: static text, open without login (it is needed before the first one)."""

    template_name = "accounts/help.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["base_template"] = (
            "accounts/owner/base.html" if self.request.user.is_authenticated else "base.html"
        )
        return context
