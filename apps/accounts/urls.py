from django.contrib.auth.views import LogoutView
from django.urls import path

from .views import auth, links, otp, owner, pages

app_name = "accounts"

urlpatterns = [
    path("accounts/login/", auth.OwnerLoginView.as_view(), name="login"),
    path("accounts/logout/", LogoutView.as_view(), name="logout"),
    path("accounts/profile/", auth.profile, name="profile"),
    path("accounts/password/", auth.OwnerPasswordChangeView.as_view(), name="password_change"),
    path("accounts/password/forgot/", auth.forgot_password, name="password_forgot"),
    path(
        "accounts/password/forgot/done/",
        auth.forgot_password_done,
        name="password_forgot_done",
    ),
    path("accounts/invite/<str:token>/", links.invite_token, name="invite_token"),
    path("accounts/invite/", links.invite_accept, name="invite_accept"),
    path("accounts/reset/<str:token>/", links.reset_token, name="reset_token"),
    path("accounts/reset/", links.reset_confirm, name="reset_confirm"),
    path("accounts/2fa/setup/", otp.otp_setup, name="otp_setup"),
    path("accounts/2fa/verify/", otp.otp_verify, name="otp_verify"),
    path("accounts/2fa/backup-codes/", otp.otp_backup_codes, name="otp_backup_codes"),
    path("privacy/", pages.PrivacyView.as_view(), name="privacy"),
    path("help/", pages.HelpView.as_view(), name="help"),
    path("my/", owner.my_units, name="my_units"),
    path("my/units/<int:unit_id>/", owner.owner_unit, name="owner_unit"),
    path(
        "my/units/<int:unit_id>/statement/",
        owner.owner_statement_print,
        name="owner_statement_print",
    ),
    path(
        "my/units/<int:unit_id>/receipts/<int:payment_id>/",
        owner.owner_receipt,
        name="owner_receipt",
    ),
    path(
        "my/buildings/<int:building_id>/report/",
        owner.owner_building_report,
        name="owner_building_report",
    ),
]
