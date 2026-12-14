from django.views.generic import TemplateView


class PrivacyView(TemplateView):
    template_name = "accounts/privacy.html"
