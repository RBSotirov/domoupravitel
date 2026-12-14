from django.urls import path

from . import views

app_name = "community"

urlpatterns = [
    path("my/announcements/", views.announcements, name="announcements"),
    path("my/announcements/<int:pk>/", views.announcement_detail, name="announcement_detail"),
    path(
        "my/announcements/<int:pk>/attachment/",
        views.announcement_attachment,
        name="announcement_attachment",
    ),
    path("my/repairs/", views.repairs, name="repairs"),
    path("my/repairs/<int:pk>/", views.repair_detail, name="repair_detail"),
    path("my/issues/", views.issues, name="issues"),
    path("my/issues/new/", views.issue_new, name="issue_new"),
    path("my/issues/<int:pk>/", views.issue_detail, name="issue_detail"),
    path("my/issues/<int:pk>/photo/", views.issue_photo, name="issue_photo"),
]
