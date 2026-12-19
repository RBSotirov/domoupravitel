from django.contrib import admin
from django.urls import include, path

from apps.accounts.views.auth import admin_login_redirect
from apps.adminui.views import help_view
from apps.core.views import healthz, index

urlpatterns = [
    path("", index, name="index"),
    path("healthz", healthz, name="healthz"),
    path("admin/login/", admin_login_redirect, name="admin_login_redirect"),
    path("admin/help/", admin.site.admin_view(help_view), name="admin_help"),
    path("admin/", admin.site.urls),
    path("", include("apps.accounts.urls")),
    path("", include("apps.community.urls")),
]
