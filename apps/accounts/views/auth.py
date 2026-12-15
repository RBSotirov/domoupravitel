from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView, PasswordChangeView
from django.core.exceptions import PermissionDenied
from django.http import HttpResponseRedirect
from django.shortcuts import redirect, render, resolve_url
from django.urls import reverse, reverse_lazy
from django.utils.http import url_has_allowed_host_and_scheme, urlencode
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters

from .. import emails, security
from ..forms import EmailChangeForm, ForgotPasswordForm, LoginForm, NotificationPrefsForm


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
@sensitive_post_parameters("password")
@login_required
def profile(request):
    account = getattr(request.user, "owner_account", None)
    email_form = EmailChangeForm(request.user)
    prefs_form = NotificationPrefsForm(instance=account) if account else None
    if request.method == "POST":
        which = request.POST.get("form")
        if which == "email":
            email_form = EmailChangeForm(request.user, request.POST)
            if email_form.is_valid():
                try:
                    emails.change_email(request.user, email_form.cleaned_data["email"])
                except ValueError:
                    email_form.add_error("email", "Това е текущият email.")
                else:
                    messages.success(request, "Email-ът е сменен.")
                    return redirect("accounts:profile")
        elif which == "notifications":
            if account is None:
                raise PermissionDenied
            prefs_form = NotificationPrefsForm(request.POST, instance=account)
            if prefs_form.is_valid():
                saved = prefs_form.save(commit=False)
                saved.save(update_fields=list(prefs_form.fields))
                messages.success(request, "Настройките за писма са запазени.")
                return redirect("accounts:profile")
    context = {
        "person": account.person if account else None,
        "email_form": email_form,
        "prefs_form": prefs_form,
    }
    return render(request, "accounts/profile.html", context)


@never_cache
@sensitive_post_parameters("identifier")
def forgot_password(request):
    form = ForgotPasswordForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        emails.request_password_reset(form.cleaned_data["identifier"], security.client_ip(request))
        return redirect("accounts:password_forgot_done")
    return render(request, "accounts/password_forgot.html", {"form": form})


@never_cache
def forgot_password_done(request):
    return render(request, "accounts/password_forgot_done.html")


def admin_login_redirect(request):
    """/admin/login/ is the shared login; only a safe ``next`` is kept."""
    target = reverse("accounts:login")
    next_url = request.GET.get("next", "")
    if next_url and url_has_allowed_host_and_scheme(
        next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        target += "?" + urlencode({"next": next_url})
    return HttpResponseRedirect(target)
