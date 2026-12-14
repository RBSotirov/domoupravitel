import django.core.validators
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

import apps.expenses.models


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("billing", "0001_initial"),
        ("registry", "0001_initial"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="ExpenseCategory",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("name", models.CharField(max_length=100, unique=True, verbose_name="име")),
                ("is_active", models.BooleanField(default=True, verbose_name="активна")),
            ],
            options={
                "verbose_name": "категория разход",
                "verbose_name_plural": "категории разходи",
                "ordering": ["name"],
            },
        ),
        migrations.CreateModel(
            name="Expense",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("spent_on", models.DateField(verbose_name="дата на разхода")),
                (
                    "amount",
                    models.DecimalField(decimal_places=2, max_digits=12, verbose_name="сума"),
                ),
                (
                    "supplier",
                    models.CharField(
                        blank=True, default="", max_length=200, verbose_name="доставчик"
                    ),
                ),
                ("description", models.TextField(verbose_name="описание")),
                (
                    "document_number",
                    models.CharField(
                        blank=True, default="", max_length=100, verbose_name="№ на документ"
                    ),
                ),
                (
                    "document_file",
                    models.FileField(
                        blank=True,
                        upload_to="expenses/%Y/%m/",
                        validators=[
                            django.core.validators.FileExtensionValidator(
                                allowed_extensions=["pdf", "jpg", "jpeg", "png"]
                            ),
                            apps.expenses.models.validate_document_size,
                        ],
                        verbose_name="документ",
                    ),
                ),
                (
                    "method",
                    models.CharField(
                        choices=[("cash", "В брой"), ("bank", "Банков превод")],
                        default="bank",
                        max_length=10,
                        verbose_name="начин на плащане",
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("is_cancelled", models.BooleanField(default=False, verbose_name="анулиран")),
                ("cancelled_at", models.DateTimeField(blank=True, null=True)),
                (
                    "cancel_reason",
                    models.CharField(
                        blank=True,
                        default="",
                        max_length=300,
                        verbose_name="причина за анулиране",
                    ),
                ),
                (
                    "building",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="expenses",
                        to="registry.building",
                        verbose_name="сграда",
                    ),
                ),
                (
                    "cancelled_by",
                    models.ForeignKey(
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "category",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="expenses",
                        to="expenses.expensecategory",
                        verbose_name="категория",
                    ),
                ),
                (
                    "created_by",
                    models.ForeignKey(
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                        verbose_name="въведено от",
                    ),
                ),
                (
                    "fund",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="expenses",
                        to="billing.fund",
                        verbose_name="фонд",
                    ),
                ),
            ],
            options={
                "verbose_name": "разход",
                "verbose_name_plural": "разходи",
                "ordering": ["-spent_on", "-pk"],
                "permissions": [("cancel_expense", "Може да анулира разходи")],
                "indexes": [
                    models.Index(fields=["building", "spent_on"], name="expenses_exp_bld_spent")
                ],
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(("amount__gt", 0)),
                        name="expenses_expense_amount_positive",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            ("is_cancelled", False),
                            models.Q(
                                ("cancelled_at__isnull", False),
                                models.Q(("cancel_reason", ""), _negated=True),
                            ),
                            _connector="OR",
                        ),
                        name="expenses_expense_cancel_complete",
                    ),
                ],
            },
        ),
        migrations.CreateModel(
            name="FundOpeningBalance",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("as_of", models.DateField(verbose_name="към дата")),
                (
                    "amount",
                    models.DecimalField(
                        decimal_places=2,
                        help_text=(
                            "Салдото на фонда към датата на старт на системата. "
                            "Може да е отрицателно."
                        ),
                        max_digits=12,
                        verbose_name="сума",
                    ),
                ),
                ("note", models.TextField(blank=True, default="", verbose_name="бележка")),
                (
                    "fund",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="opening_balance",
                        to="billing.fund",
                        verbose_name="фонд",
                    ),
                ),
            ],
            options={
                "verbose_name": "начално салдо на фонд",
                "verbose_name_plural": "начални салда на фондове",
            },
        ),
        migrations.CreateModel(
            name="ReportSettings",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                (
                    "show_debtor_units",
                    models.BooleanField(
                        default=False,
                        help_text="Само номера на обекти и суми, без имена.",
                        verbose_name="Отчетът за входа показва обектите с просрочие",
                    ),
                ),
                (
                    "building",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="report_settings",
                        to="registry.building",
                        verbose_name="сграда",
                    ),
                ),
            ],
            options={
                "verbose_name": "настройки на отчетите",
                "verbose_name_plural": "настройки на отчетите",
            },
        ),
    ]
