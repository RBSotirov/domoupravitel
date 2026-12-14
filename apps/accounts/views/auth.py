from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView, PasswordChangeView
from django.http import HttpResponseRedirect
from django.shortcuts import render, resolve_url
from django.urls import reverse, reverse_lazy
from django.utils.http import url_has_allowed_host_and_scheme, urlencode
from django.views.decorators.cache import never_cache

from ..forms import LoginForm


class OwnerLoginView(LoginView):
    template_name = "accounts/login.html"
    authentication_form = LoginForm
    redirect_authenticated_user = False

    def get_default_redirect_url(self):
        if self.request.user.is_staff:
            return resolve_url("admin:index")
        return resolve_url(settings.LOGIN_REDIRECT_URL)

    def form_valid(self, form):
        response = super().form_valid(form)
        # After super(): auth_login cycles the session key first.
        if form.cleaned_data.get("remember_me"):
            self.request.session.set_expiry(settings.ACCOUNTS_REMEMBER_ME_SECONDS)
        else:
            self.request.session.set_expiry(0)
        return response


class OwnerPasswordChangeView(PasswordChangeView):
    template_name = "accounts/password_change.html"
    success_url = reverse_lazy("accounts:profile")

    def form_valid(self, form):
        messages.success(self.request, "Паролата е сменена.")
        return super().form_valid(form)


@never_cache
@login_required
def profile(request):
    account = getattr(request.user, "owner_account", None)
    context = {"person": account.person if account else None}
    return render(request, "accounts/profile.html", context)


def admin_login_redirect(request):
    """/admin/login/ is the shared login; only a safe ``next`` is kept."""
    target = reverse("accounts:login")
    next_url = request.GET.get("next", "")
    if next_url and url_has_allowed_host_and_scheme(
        next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        target += "?" + urlencode({"next": next_url})
    return HttpResponseRedirect(target)
