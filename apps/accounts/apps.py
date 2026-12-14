from django.apps import AppConfig


class AccountsConfig(AppConfig):
    name = "apps.accounts"
    default_auto_field = "django.db.models.BigAutoField"
    verbose_name = "Акаунти"

    def ready(self):
        from . import security

        security.connect_signals()
