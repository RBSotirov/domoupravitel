from django.contrib import messages
from django.contrib.auth.forms import SetPasswordForm
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.debug import sensitive_post_parameters

from .. import services
from ..forms import AcceptInvitationForm
from ..models import Invitation
from ..tokens import hash_token

INVITE_SESSION_KEY = "accounts_invite_hash"
RESET_SESSION_KEY = "accounts_reset_hash"


def _no_referrer(response):
    response["Referrer-Policy"] = "no-referrer"
    return response


def _stash_and_redirect(request, token, session_key, target):
    request.session[session_key] = hash_token(token)
    return _no_referrer(redirect(target))


# Any method, never a 4xx: the path of a 4xx response is logged, and it holds the token.
@csrf_exempt
@never_cache
def invite_token(request, token):
    return _stash_and_redirect(request, token, INVITE_SESSION_KEY, "accounts:invite_accept")


@csrf_exempt
@never_cache
def reset_token(request, token):
    return _stash_and_redirect(request, token, RESET_SESSION_KEY, "accounts:reset_confirm")


def _status_page(request, code):
    context = {"message": services.LINK_MESSAGES[code]}
    return _no_referrer(render(request, "accounts/link_status.html", context))


@never_cache
@sensitive_post_parameters("password1", "password2")
def invite_accept(request):
    token_hash = request.session.get(INVITE_SESSION_KEY, "")
    state, invitation = services.link_status(token_hash, Invitation.Purpose.INVITE)
    if state != "active":
        return _status_page(request, state)
    form = AcceptInvitationForm(request.POST or None, email=invitation.email)
    if request.method == "POST" and form.is_valid():
        try:
            services.accept_invitation(
                token_hash,
                username=form.cleaned_data["username"],
                password=form.cleaned_data["password1"],
            )
        except services.LinkError as exc:
            if exc.code != "username_taken":
                return _status_page(request, exc.code)
            form.add_error("username", exc.message)
        else:
            request.session.pop(INVITE_SESSION_KEY, None)
            messages.success(request, "Акаунтът е създаден. Влезте.")
            return redirect("accounts:login")
    return _no_referrer(render(request, "accounts/invite_accept.html", {"form": form}))


@never_cache
@sensitive_post_parameters("new_password1", "new_password2")
def reset_confirm(request):
    token_hash = request.session.get(RESET_SESSION_KEY, "")
    state, invitation = services.link_status(token_hash, Invitation.Purpose.PASSWORD_RESET)
    if state != "active":
        return _status_page(request, state)
    form = SetPasswordForm(invitation.user, request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            services.complete_password_reset(
                token_hash, password=form.cleaned_data["new_password1"]
            )
        except services.LinkError as exc:
            return _status_page(request, exc.code)
        request.session.pop(RESET_SESSION_KEY, None)
        messages.success(request, "Паролата е сменена. Влезте.")
        return redirect("accounts:login")
    return _no_referrer(render(request, "accounts/reset_confirm.html", {"form": form}))
