from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone


class OwnerAccount(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="owner_account",
        verbose_name="потребител",
    )
    person = models.ForeignKey(
        "registry.Person",
        on_delete=models.PROTECT,
        related_name="owner_accounts",
        verbose_name="лице",
    )
    created_at = models.DateTimeField("създаден на", auto_now_add=True)
    email_announcements = models.BooleanField("Писма за нови обяви", default=True)
    email_issues = models.BooleanField("Писма за моите сигнали", default=True)
    email_statements = models.BooleanField("Месечно извлечение", default=True)

    class Meta:
        verbose_name = "Акаунт на собственик"
        verbose_name_plural = "Акаунти на собственици"
        constraints = [
            models.UniqueConstraint(fields=["person"], name="accounts_owneraccount_unique_person"),
        ]

    def __str__(self) -> str:
        return f"{self.user.get_username()} → {self.person}"


class Invitation(models.Model):
    class Purpose(models.TextChoices):
        INVITE = "invite", "Покана"
        PASSWORD_RESET = "password_reset", "Нова парола"

    purpose = models.CharField("вид", max_length=20, choices=Purpose.choices)
    person = models.ForeignKey(
        "registry.Person",
        on_delete=models.PROTECT,
        related_name="invitations",
        verbose_name="лице",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="потребител",
    )
    email = models.EmailField("имейл", blank=True, default="")
    token_hash = models.CharField("хеш на токена", max_length=64, unique=True, editable=False)
    expires_at = models.DateTimeField("изтича на")
    used_at = models.DateTimeField("използван на", null=True, blank=True)
    revoked_at = models.DateTimeField("отменен на", null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="създаден от",
    )
    created_at = models.DateTimeField("създаден на", auto_now_add=True)

    class Meta:
        verbose_name = "Покана / линк"
        verbose_name_plural = "Покани / линкове"
        ordering = ["-created_at", "-pk"]
        constraints = [
            models.CheckConstraint(
                condition=Q(purpose="invite", user__isnull=True)
                | Q(purpose="password_reset", user__isnull=False),
                name="accounts_invitation_user_matches_purpose",
            ),
            models.CheckConstraint(
                condition=Q(used_at__isnull=True) | Q(revoked_at__isnull=True),
                name="accounts_invitation_not_used_and_revoked",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.get_purpose_display()}: {self.person}"

    def state(self, now=None) -> str:
        now = now or timezone.now()
        if self.used_at is not None:
            return "used"
        if self.revoked_at is not None:
            return "revoked"
        if self.expires_at <= now:
            return "expired"
        return "active"

    def is_usable(self, now=None) -> bool:
        return self.state(now) == "active"


class PasswordResetRequest(models.Model):
    """Throttle rows for "forgot password": keyed hashes only, no IP, email or username."""

    key_hash = models.CharField(max_length=64, db_index=True)
    created_at = models.DateTimeField(db_index=True, default=timezone.now)

    def __str__(self):
        return f"reset-throttle {self.pk}"
