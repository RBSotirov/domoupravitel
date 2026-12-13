import decimal

import django.core.validators
import django.db.models.deletion
import django.db.models.expressions
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("registry", "0001_initial"),
    ]

    operations = [
        migrations.CreateModel(
            name="Fund",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("name", models.CharField(max_length=200, verbose_name="име")),
                ("description", models.TextField(blank=True, default="", verbose_name="описание")),
                ("is_active", models.BooleanField(default=True, verbose_name="активен")),
                (
                    "min_monthly_per_unit",
                    models.DecimalField(
                        blank=True,
                        decimal_places=2,
                        help_text="Минимална месечна вноска на обект. Само предупреждение.",
                        max_digits=12,
                        null=True,
                        validators=[django.core.validators.MinValueValidator(decimal.Decimal("0"))],
                        verbose_name="минимална месечна вноска на обект",
                    ),
                ),
                (
                    "building",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="funds",
                        to="registry.building",
                        verbose_name="сграда",
                    ),
                ),
            ],
            options={
                "verbose_name": "фонд",
                "verbose_name_plural": "фондове",
                "ordering": ["building__name", "name"],
            },
        ),
        migrations.CreateModel(
            name="Period",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                (
                    "year",
                    models.PositiveSmallIntegerField(
                        validators=[
                            django.core.validators.MinValueValidator(2000),
                            django.core.validators.MaxValueValidator(2100),
                        ],
                        verbose_name="година",
                    ),
                ),
                (
                    "month",
                    models.PositiveSmallIntegerField(
                        validators=[
                            django.core.validators.MinValueValidator(1),
                            django.core.validators.MaxValueValidator(12),
                        ],
                        verbose_name="месец",
                    ),
                ),
                ("is_closed", models.BooleanField(default=False, verbose_name="затворен")),
            ],
            options={
                "verbose_name": "период",
                "verbose_name_plural": "периоди",
                "ordering": ["-year", "-month"],
            },
        ),
        migrations.CreateModel(
            name="ChargeType",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("name", models.CharField(max_length=200, verbose_name="име")),
                ("is_active", models.BooleanField(default=True, verbose_name="активен")),
                (
                    "frequency",
                    models.CharField(
                        choices=[
                            ("monthly", "Месечно"),
                            ("quarterly", "На 3 месеца"),
                            ("semiannual", "На 6 месеца"),
                            ("yearly", "Годишно"),
                            ("once", "Еднократно"),
                        ],
                        max_length=20,
                        verbose_name="периодичност",
                    ),
                ),
                (
                    "amount_mode",
                    models.CharField(
                        choices=[
                            ("rate", "Ставка на обект"),
                            ("total", "Обща сума за разпределяне"),
                        ],
                        max_length=10,
                        verbose_name="вид сума",
                    ),
                ),
                (
                    "method",
                    models.CharField(
                        choices=[
                            ("per_unit", "Фиксирана сума на обект"),
                            ("equal", "Поравно"),
                            ("per_resident", "На обитател"),
                            ("per_m2", "На кв. м"),
                            ("ideal_share", "По идеални части"),
                        ],
                        max_length=20,
                        verbose_name="метод",
                    ),
                ),
                (
                    "amount",
                    models.DecimalField(
                        decimal_places=2,
                        max_digits=12,
                        validators=[
                            django.core.validators.MinValueValidator(decimal.Decimal("0.01"))
                        ],
                        verbose_name="сума",
                    ),
                ),
                (
                    "scope",
                    models.CharField(
                        choices=[
                            ("all", "Всички активни обекти"),
                            ("filter", "По условие"),
                            ("manual", "Избрани обекти"),
                        ],
                        default="all",
                        max_length=10,
                        verbose_name="обхват",
                    ),
                ),
                (
                    "kinds",
                    models.JSONField(blank=True, default=list, verbose_name="видове обекти"),
                ),
                (
                    "min_floor",
                    models.SmallIntegerField(
                        blank=True, help_text="1 = без партера", null=True, verbose_name="от етаж"
                    ),
                ),
                (
                    "exclusion_reason",
                    models.CharField(
                        blank=True, max_length=300, verbose_name="причина за изключване"
                    ),
                ),
                ("valid_from", models.DateField(verbose_name="валиден от")),
                (
                    "valid_to",
                    models.DateField(
                        blank=True,
                        help_text="Последният ден на месеца. Празно = без край.",
                        null=True,
                        verbose_name="валиден до",
                    ),
                ),
                (
                    "due_day",
                    models.PositiveSmallIntegerField(
                        blank=True,
                        null=True,
                        validators=[
                            django.core.validators.MinValueValidator(1),
                            django.core.validators.MaxValueValidator(28),
                        ],
                        verbose_name="ден на падеж",
                    ),
                ),
                (
                    "due_date",
                    models.DateField(blank=True, null=True, verbose_name="дата на падеж"),
                ),
                (
                    "decision_date",
                    models.DateField(blank=True, null=True, verbose_name="дата на решението"),
                ),
                (
                    "decision_file",
                    models.FileField(
                        blank=True,
                        upload_to="billing/decisions/%Y/",
                        verbose_name="файл с решението",
                    ),
                ),
                ("note", models.TextField(blank=True, default="", verbose_name="бележка")),
                (
                    "building",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="charge_types",
                        to="registry.building",
                        verbose_name="сграда",
                    ),
                ),
                (
                    "entrance",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        to="registry.entrance",
                        verbose_name="вход",
                    ),
                ),
                (
                    "excluded_units",
                    models.ManyToManyField(
                        blank=True,
                        related_name="excluded_from_charge_types",
                        to="registry.unit",
                        verbose_name="изключени обекти",
                    ),
                ),
                (
                    "fund",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="charge_types",
                        to="billing.fund",
                        verbose_name="фонд",
                    ),
                ),
                (
                    "units",
                    models.ManyToManyField(
                        blank=True,
                        related_name="manual_charge_types",
                        to="registry.unit",
                        verbose_name="избрани обекти",
                    ),
                ),
            ],
            options={
                "verbose_name": "вид задължение",
                "verbose_name_plural": "видове задължения",
                "ordering": ["building__name", "name", "valid_from"],
            },
        ),
        migrations.CreateModel(
            name="Charge",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                (
                    "amount",
                    models.DecimalField(decimal_places=2, max_digits=12, verbose_name="сума"),
                ),
                ("due_date", models.DateField(verbose_name="падеж")),
                ("basis", models.CharField(max_length=255, verbose_name="основание")),
                ("created_at", models.DateTimeField(auto_now_add=True, verbose_name="създадено")),
                (
                    "charge_type",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="charges",
                        to="billing.chargetype",
                        verbose_name="вид задължение",
                    ),
                ),
                (
                    "period",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="charges",
                        to="billing.period",
                        verbose_name="период",
                    ),
                ),
                (
                    "unit",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="charges",
                        to="registry.unit",
                        verbose_name="обект",
                    ),
                ),
            ],
            options={
                "verbose_name": "задължение",
                "verbose_name_plural": "задължения",
                "ordering": [
                    "-period__year",
                    "-period__month",
                    "unit__entrance__name",
                    "unit__floor",
                    "unit__number",
                ],
            },
        ),
        migrations.AddConstraint(
            model_name="fund",
            constraint=models.UniqueConstraint(
                fields=("building", "name"), name="billing_fund_unique_name"
            ),
        ),
        migrations.AddConstraint(
            model_name="period",
            constraint=models.UniqueConstraint(
                fields=("year", "month"), name="billing_period_unique_month"
            ),
        ),
        migrations.AddConstraint(
            model_name="period",
            constraint=models.CheckConstraint(
                condition=models.Q(("month__gte", 1), ("month__lte", 12)),
                name="billing_period_month_range",
            ),
        ),
        migrations.AddConstraint(
            model_name="chargetype",
            constraint=models.CheckConstraint(
                condition=models.Q(("amount__gt", 0)), name="billing_chargetype_amount_positive"
            ),
        ),
        migrations.AddConstraint(
            model_name="chargetype",
            constraint=models.CheckConstraint(
                condition=models.Q(("valid_to__isnull", True))
                | models.Q(("valid_to__gte", django.db.models.expressions.F("valid_from"))),
                name="billing_chargetype_period_order",
            ),
        ),
        migrations.AddConstraint(
            model_name="chargetype",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("amount_mode", "rate"),
                    ("method__in", ["per_m2", "per_resident", "per_unit"]),
                )
                | models.Q(
                    ("amount_mode", "total"),
                    ("method__in", ["equal", "ideal_share", "per_m2", "per_resident"]),
                ),
                name="billing_chargetype_method_mode",
            ),
        ),
        migrations.AddConstraint(
            model_name="chargetype",
            constraint=models.CheckConstraint(
                condition=models.Q(("due_day__isnull", True))
                | models.Q(("due_day__gte", 1), ("due_day__lte", 28)),
                name="billing_chargetype_due_day_range",
            ),
        ),
        migrations.AddConstraint(
            model_name="charge",
            constraint=models.UniqueConstraint(
                fields=("unit", "period", "charge_type"), name="billing_charge_unique"
            ),
        ),
        migrations.AddConstraint(
            model_name="charge",
            constraint=models.CheckConstraint(
                condition=models.Q(("amount__gte", 0)), name="billing_charge_amount_nonneg"
            ),
        ),
    ]
