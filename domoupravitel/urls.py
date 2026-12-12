from django.contrib import admin
from django.urls import path

from apps.core.views import healthz, index

urlpatterns = [
    path("", index, name="index"),
    path("healthz", healthz, name="healthz"),
    path("admin/", admin.site.urls),
]
