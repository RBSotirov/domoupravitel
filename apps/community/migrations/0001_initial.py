import decimal

import django.core.validators
import django.db.models.deletion
import django.db.models.expressions
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models

import apps.community.uploads
import apps.community.validators
import apps.expenses.models


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("billing", "0001_initial"),
        ("expenses", "0002_document_file_validators"),
        ("registry", "0001_initial"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="Announcement",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("title", models.CharField(max_length=200, verbose_name="заглавие")),
                (
                    "body",
                    models.TextField(help_text="Обикновен текст, без HTML.", verbose_name="текст"),
                ),
                ("is_pinned", models.BooleanField(default=False, verbose_name="закачена")),
                (
                    "published_at",
                    models.DateTimeField(
                        blank=True,
                        help_text="Празно = чернова.",
                        null=True,
                        verbose_name="публикувана на",
                    ),
                ),
                (
                    "expires_at",
                    models.DateTimeField(blank=True, null=True, verbose_name="изтича на"),
                ),
                (
                    "attachment",
                    models.FileField(
                        blank=True,
                        upload_to=apps.community.uploads.announcement_path,
                        validators=[
                            django.core.validators.FileExtensionValidator(
                                ["pdf", "jpg", "jpeg", "png"]
                            ),
                            apps.expenses.models.validate_document_size,
                            apps.community.validators.validate_upload_signature,
                        ],
                        verbose_name="прикачен файл",
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True, verbose_name="създадена")),
                ("updated_at", models.DateTimeField(auto_now=True, verbose_name="променена")),
                (
                    "building",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="announcements",
                        to="registry.building",
                        verbose_name="сграда",
                    ),
                ),
                (
                    "created_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                        verbose_name="създадена от",
                    ),
                ),
            ],
            options={
                "verbose_name": "обява",
                "verbose_name_plural": "обяви",
                "ordering": ["-is_pinned", "-published_at", "-pk"],
            },
        ),
        migrations.AddConstraint(
            model_name="announcement",
            constraint=models.CheckConstraint(
                condition=models.Q(("published_at__isnull", True))
                | models.Q(("expires_at__isnull", True))
                | models.Q(("expires_at__gt", django.db.models.expressions.F("published_at"))),
                name="community_announcement_expiry_after_publish",
            ),
        ),
        migrations.CreateModel(
            name="Repair",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("title", models.CharField(max_length=200, verbose_name="заглавие")),
                ("description", models.TextField(blank=True, verbose_name="описание")),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("proposed", "предложен"),
                            ("approved", "одобрен"),
                            ("in_progress", "в изпълнение"),
                            ("done", "завършен"),
                            ("cancelled", "отказан"),
                        ],
                        default="proposed",
                        max_length=20,
                        verbose_name="статус",
                    ),
                ),
                (
                    "estimated_cost",
                    models.DecimalField(
                        decimal_places=2,
                        max_digits=12,
                        validators=[django.core.validators.MinValueValidator(decimal.Decimal("0"))],
                        verbose_name="прогнозна цена",
                    ),
                ),
                (
                    "actual_cost",
                    models.DecimalField(
                        blank=True,
                        decimal_places=2,
                        max_digits=12,
                        null=True,
                        validators=[django.core.validators.MinValueValidator(decimal.Decimal("0"))],
                        verbose_name="реална цена",
                    ),
                ),
                (
                    "contractor",
                    models.CharField(blank=True, max_length=200, verbose_name="изпълнител"),
                ),
                (
                    "decision_date",
                    models.DateField(blank=True, null=True, verbose_name="дата на решението"),
                ),
                (
                    "decision_note",
                    models.TextField(
                        blank=True,
                        help_text=(
                            "TODO: правилата по ЗУЕС (кой решава и с какво мнозинство) "
                            "— свободен текст."
                        ),
                        verbose_name="решение",
                    ),
                ),
                ("started_on", models.DateField(blank=True, null=True, verbose_name="начало")),
                ("finished_on", models.DateField(blank=True, null=True, verbose_name="край")),
                (
                    "is_public",
                    models.BooleanField(
                        default=True,
                        help_text="Вътрешните бележки и изпълнителят никога не се показват.",
                        verbose_name="видим за собствениците",
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True, verbose_name="създаден")),
                ("updated_at", models.DateTimeField(auto_now=True, verbose_name="променен")),
                (
                    "building",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="repairs",
                        to="registry.building",
                        verbose_name="сграда",
                    ),
                ),
                (
                    "charge_type",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="repairs",
                        to="billing.chargetype",
                        verbose_name="вид задължение",
                    ),
                ),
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
                    "expenses",
                    models.ManyToManyField(
                        blank=True,
                        related_name="repairs",
                        to="expenses.expense",
                        verbose_name="свързани разходи",
                    ),
                ),
                (
                    "fund",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="repairs",
                        to="billing.fund",
                        verbose_name="фонд",
                    ),
                ),
            ],
            options={
                "verbose_name": "ремонт",
                "verbose_name_plural": "ремонти",
                "ordering": ["-created_at", "-pk"],
            },
        ),
        migrations.AddConstraint(
            model_name="repair",
            constraint=models.CheckConstraint(
                condition=models.Q(("estimated_cost__gte", 0)),
                name="community_repair_estimated_nonneg",
            ),
        ),
        migrations.AddConstraint(
            model_name="repair",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("actual_cost__isnull", True), ("actual_cost__gte", 0), _connector="OR"
                ),
                name="community_repair_actual_nonneg",
            ),
        ),
        migrations.CreateModel(
            name="RepairStatusChange",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("from_status", models.CharField(blank=True, max_length=20, verbose_name="от")),
                ("to_status", models.CharField(max_length=20, verbose_name="към")),
                (
                    "changed_at",
                    models.DateTimeField(default=django.utils.timezone.now, verbose_name="кога"),
                ),
                (
                    "note",
                    models.TextField(
                        blank=True, help_text="Вътрешна, не се показва.", verbose_name="бележка"
                    ),
                ),
                (
                    "changed_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                        verbose_name="променил",
                    ),
                ),
                (
                    "repair",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="status_changes",
                        to="community.repair",
                        verbose_name="ремонт",
                    ),
                ),
            ],
            options={
                "verbose_name": "промяна на статус на ремонт",
                "verbose_name_plural": "история на статуса",
                "ordering": ["changed_at", "pk"],
                "abstract": False,
            },
        ),
        migrations.CreateModel(
            name="Issue",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("location", models.CharField(max_length=200, verbose_name="място")),
                ("title", models.CharField(max_length=200, verbose_name="заглавие")),
                ("description", models.TextField(verbose_name="описание")),
                (
                    "photo",
                    models.FileField(
                        blank=True,
                        upload_to=apps.community.uploads.issue_photo_path,
                        validators=[
                            django.core.validators.FileExtensionValidator(["jpg", "jpeg", "png"]),
                            apps.expenses.models.validate_document_size,
                            apps.community.validators.validate_upload_signature,
                        ],
                        verbose_name="снимка",
                    ),
                ),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("new", "нов"),
                            ("in_progress", "в работа"),
                            ("resolved", "решен"),
                            ("rejected", "отхвърлен"),
                        ],
                        default="new",
                        max_length=20,
                        verbose_name="статус",
                    ),
                ),
                ("staff_note", models.TextField(blank=True, verbose_name="вътрешна бележка")),
                (
                    "public_reply",
                    models.TextField(blank=True, verbose_name="отговор към подателя"),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True, verbose_name="подаден")),
                ("updated_at", models.DateTimeField(auto_now=True, verbose_name="променен")),
                (
                    "building",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="issues",
                        to="registry.building",
                        verbose_name="сграда",
                    ),
                ),
                (
                    "repair",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="issues",
                        to="community.repair",
                        verbose_name="ремонт",
                    ),
                ),
                (
                    "submitted_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="submitted_issues",
                        to=settings.AUTH_USER_MODEL,
                        verbose_name="подаден от",
                    ),
                ),
                (
                    "unit",
                    models.ForeignKey(
                        blank=True,
                        help_text="Празно = обща част.",
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="issues",
                        to="registry.unit",
                        verbose_name="обект",
                    ),
                ),
            ],
            options={
                "verbose_name": "сигнал",
                "verbose_name_plural": "сигнали",
                "ordering": ["-created_at", "-pk"],
            },
        ),
        migrations.CreateModel(
            name="IssueStatusChange",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("from_status", models.CharField(blank=True, max_length=20, verbose_name="от")),
                ("to_status", models.CharField(max_length=20, verbose_name="към")),
                (
                    "changed_at",
                    models.DateTimeField(default=django.utils.timezone.now, verbose_name="кога"),
                ),
                (
                    "note",
                    models.TextField(
                        blank=True, help_text="Вътрешна, не се показва.", verbose_name="бележка"
                    ),
                ),
                (
                    "changed_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                        verbose_name="променил",
                    ),
                ),
                (
                    "issue",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="status_changes",
                        to="community.issue",
                        verbose_name="сигнал",
                    ),
                ),
            ],
            options={
                "verbose_name": "промяна на статус на сигнал",
                "verbose_name_plural": "история на статуса",
                "ordering": ["changed_at", "pk"],
                "abstract": False,
            },
        ),
    ]
