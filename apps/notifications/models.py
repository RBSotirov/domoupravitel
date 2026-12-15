from django.conf import settings
from django.db import models
from django.db.models import Q


class OutgoingEmail(models.Model):
    class Kind(models.TextChoices):
        INVITE = "invite", "покана"
        PASSWORD_RESET = "password_reset", "нова парола"
        ANNOUNCEMENT = "announcement", "обява"
        ISSUE = "issue", "сигнал"
        STATEMENT = "statement", "месечно извлечение"
        ACCOUNT = "account", "промяна в акаунта"

    class Status(models.TextChoices):
        PENDING = "pending", "чака"
        SENT = "sent", "изпратено"
        FAILED = "failed", "неуспешно"
        SKIPPED = "skipped", "пропуснато"

    to_email = models.EmailField("до")
    subject = models.CharField("тема", max_length=255)
    body = models.TextField("текст")
    html_body = models.TextField("HTML", blank=True, default="")
    kind = models.CharField("вид", max_length=20, choices=Kind.choices)
    status = models.CharField(
        "статус", max_length=10, choices=Status.choices, default=Status.PENDING, db_index=True
    )
    attempts = models.PositiveSmallIntegerField("опити", default=0)
    last_error = models.CharField("последна грешка", max_length=255, blank=True, default="")
    has_secret = models.BooleanField(
        "с еднократен линк",
        default=False,
        help_text="Линкът е скрит в записания текст; писмото не се изпраща повторно.",
    )
    dedupe_key = models.CharField(max_length=100, blank=True, default="")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="потребител",
    )
    building = models.ForeignKey(
        "registry.Building",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="сграда",
    )
    unit = models.ForeignKey(
        "registry.Unit",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="обект",
    )
    created_at = models.DateTimeField("създадено", auto_now_add=True)
    sent_at = models.DateTimeField("изпратено на", null=True, blank=True)
    claimed_at = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        verbose_name = "изходящо писмо"
        verbose_name_plural = "изходящи писма"
        ordering = ["-created_at", "-pk"]
        indexes = [models.Index(fields=["kind", "user", "dedupe_key"], name="notif_kind_user_key")]
        constraints = [
            models.CheckConstraint(
                condition=~Q(status="sent") | Q(sent_at__isnull=False),
                name="notifications_sent_has_sent_at",
            ),
        ]
        permissions = [("send_statements", "Може да праща месечни извлечения")]

    def __str__(self) -> str:
        return f"{self.get_kind_display()}: {self.subject}"
