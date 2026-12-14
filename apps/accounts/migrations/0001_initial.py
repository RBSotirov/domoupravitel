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
            name="OwnerAccount",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True, verbose_name="създаден на")),
                (
                    "person",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="owner_accounts",
                        to="registry.person",
                        verbose_name="лице",
                    ),
                ),
                (
                    "user",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="owner_account",
                        to=settings.AUTH_USER_MODEL,
                        verbose_name="потребител",
                    ),
                ),
            ],
            options={
                "verbose_name": "Акаунт на собственик",
                "verbose_name_plural": "Акаунти на собственици",
                "constraints": [
                    models.UniqueConstraint(
                        fields=("person",), name="accounts_owneraccount_unique_person"
                    )
                ],
            },
        ),
        migrations.CreateModel(
            name="Invitation",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                (
                    "purpose",
                    models.CharField(
                        choices=[("invite", "Покана"), ("password_reset", "Нова парола")],
                        max_length=20,
                        verbose_name="вид",
                    ),
                ),
                (
                    "email",
                    models.EmailField(blank=True, default="", max_length=254, verbose_name="имейл"),
                ),
                (
                    "token_hash",
                    models.CharField(
                        editable=False, max_length=64, unique=True, verbose_name="хеш на токена"
                    ),
                ),
                ("expires_at", models.DateTimeField(verbose_name="изтича на")),
                (
                    "used_at",
                    models.DateTimeField(blank=True, null=True, verbose_name="използван на"),
                ),
                (
                    "revoked_at",
                    models.DateTimeField(blank=True, null=True, verbose_name="отменен на"),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True, verbose_name="създаден на")),
                (
                    "created_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                        verbose_name="създаден от",
                    ),
                ),
                (
                    "person",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="invitations",
                        to="registry.person",
                        verbose_name="лице",
                    ),
                ),
                (
                    "user",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                        verbose_name="потребител",
                    ),
                ),
            ],
            options={
                "verbose_name": "Покана / линк",
                "verbose_name_plural": "Покани / линкове",
                "ordering": ["-created_at", "-pk"],
                "constraints": [
                    models.CheckConstraint(
                        condition=Q(("purpose", "invite"), ("user__isnull", True))
                        | Q(("purpose", "password_reset"), ("user__isnull", False)),
                        name="accounts_invitation_user_matches_purpose",
                    ),
                    models.CheckConstraint(
                        condition=Q(
                            ("used_at__isnull", True), ("revoked_at__isnull", True), _connector="OR"
                        ),
                        name="accounts_invitation_not_used_and_revoked",
                    ),
                ],
            },
        ),
    ]
