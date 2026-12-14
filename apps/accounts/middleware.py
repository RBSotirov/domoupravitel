from django.http import HttpResponse
from django.shortcuts import resolve_url
from django.urls import reverse
from django.utils.http import urlencode
from django_otp import user_has_device


class AdminAccessMiddleware:
    """Keeps owners out of /admin and makes staff pass TOTP before it."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path.startswith(reverse("admin:index")):
            blocked = self._check(request)
            if blocked is not None:
                return blocked
        return self.get_response(request)

    def _check(self, request):
        user = request.user
        if not user.is_authenticated:
            return None
        if not user.is_staff:
            return HttpResponse(
                "Нямате достъп до администрацията.",
                status=403,
                content_type="text/plain; charset=utf-8",
            )
        if user.is_verified():
            return None
        name = "accounts:otp_verify" if user_has_device(user) else "accounts:otp_setup"
        query = urlencode({"next": request.get_full_path()})
        return HttpResponse(status=302, headers={"Location": f"{resolve_url(name)}?{query}"})
