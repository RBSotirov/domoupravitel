import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models
from django.db.models import Q


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("registry", "0001_initial"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="OutgoingEmail",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("to_email", models.EmailField(max_length=254, verbose_name="до")),
                ("subject", models.CharField(max_length=255, verbose_name="тема")),
                ("body", models.TextField(verbose_name="текст")),
                ("html_body", models.TextField(blank=True, default="", verbose_name="HTML")),
                (
                    "kind",
                    models.CharField(
                        choices=[
                            ("invite", "покана"),
                            ("password_reset", "нова парола"),
                            ("announcement", "обява"),
                            ("issue", "сигнал"),
                            ("statement", "месечно извлечение"),
                            ("account", "промяна в акаунта"),
                        ],
                        max_length=20,
                        verbose_name="вид",
                    ),
                ),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("pending", "чака"),
                            ("sent", "изпратено"),
                            ("failed", "неуспешно"),
                            ("skipped", "пропуснато"),
                        ],
                        db_index=True,
                        default="pending",
                        max_length=10,
                        verbose_name="статус",
                    ),
                ),
                (
                    "attempts",
                    models.PositiveSmallIntegerField(default=0, verbose_name="опити"),
                ),
                (
                    "last_error",
                    models.CharField(
                        blank=True, default="", max_length=255, verbose_name="последна грешка"
                    ),
                ),
                (
                    "has_secret",
                    models.BooleanField(
                        default=False,
                        help_text=(
                            "Линкът е скрит в записания текст; писмото не се изпраща повторно."
                        ),
                        verbose_name="с еднократен линк",
                    ),
                ),
                ("dedupe_key", models.CharField(blank=True, default="", max_length=100)),
                ("created_at", models.DateTimeField(auto_now_add=True, verbose_name="създадено")),
                (
                    "sent_at",
                    models.DateTimeField(blank=True, null=True, verbose_name="изпратено на"),
                ),
                (
                    "claimed_at",
                    models.DateTimeField(blank=True, editable=False, null=True),
                ),
                (
                    "building",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="+",
                        to="registry.building",
                        verbose_name="сграда",
                    ),
                ),
                (
                    "unit",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="+",
                        to="registry.unit",
                        verbose_name="обект",
                    ),
                ),
                (
                    "user",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                        verbose_name="потребител",
                    ),
                ),
            ],
            options={
                "verbose_name": "изходящо писмо",
                "verbose_name_plural": "изходящи писма",
                "ordering": ["-created_at", "-pk"],
                "permissions": [("send_statements", "Може да праща месечни извлечения")],
                "indexes": [
                    models.Index(fields=["kind", "user", "dedupe_key"], name="notif_kind_user_key")
                ],
                "constraints": [
                    models.CheckConstraint(
                        condition=~Q(status="sent") | Q(sent_at__isnull=False),
                        name="notifications_sent_has_sent_at",
                    )
                ],
            },
        ),
    ]
