import django.core.validators
import django.db.models.deletion
from decimal import Decimal

from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = []

    operations = [
        migrations.CreateModel(
            name="Building",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("name", models.CharField(max_length=200, verbose_name="име")),
                ("address", models.CharField(max_length=300, verbose_name="адрес")),
                (
                    "eises_id",
                    models.CharField(
                        blank=True, default="", max_length=64, verbose_name="идентификатор в ЕИСЕС"
                    ),
                ),
                ("note", models.TextField(blank=True, default="", verbose_name="бележка")),
            ],
            options={
                "verbose_name": "сграда",
                "verbose_name_plural": "сгради",
                "ordering": ["name"],
            },
        ),
        migrations.CreateModel(
            name="Person",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("full_name", models.CharField(max_length=200, verbose_name="име")),
                (
                    "email",
                    models.EmailField(blank=True, default="", max_length=254, verbose_name="имейл"),
                ),
                (
                    "phone",
                    models.CharField(blank=True, default="", max_length=50, verbose_name="телефон"),
                ),
                ("note", models.TextField(blank=True, default="", verbose_name="бележка")),
            ],
            options={
                "verbose_name": "лице",
                "verbose_name_plural": "лица",
                "ordering": ["full_name"],
            },
        ),
        migrations.CreateModel(
            name="Entrance",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("name", models.CharField(max_length=50, verbose_name="име")),
                ("note", models.TextField(blank=True, default="", verbose_name="бележка")),
                (
                    "building",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="entrances",
                        to="registry.building",
                        verbose_name="сграда",
                    ),
                ),
            ],
            options={
                "verbose_name": "вход",
                "verbose_name_plural": "входове",
                "ordering": ["building__name", "name"],
                "constraints": [
                    models.UniqueConstraint(
                        fields=("building", "name"), name="registry_entrance_unique_name"
                    )
                ],
            },
        ),
        migrations.CreateModel(
            name="Unit",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("number", models.CharField(max_length=20, verbose_name="номер")),
                (
                    "floor",
                    models.SmallIntegerField(
                        help_text="0 = партер, отрицателно = сутерен.", verbose_name="етаж"
                    ),
                ),
                (
                    "kind",
                    models.CharField(
                        choices=[
                            ("apartment", "Апартамент"),
                            ("garage", "Гараж"),
                            ("shop", "Магазин"),
                            ("office", "Офис"),
                            ("storage", "Склад/мазе"),
                            ("other", "Друго"),
                        ],
                        max_length=20,
                        verbose_name="вид",
                    ),
                ),
                (
                    "area_m2",
                    models.DecimalField(
                        decimal_places=2,
                        max_digits=8,
                        validators=[django.core.validators.MinValueValidator(Decimal("0.01"))],
                        verbose_name="площ (кв. м)",
                    ),
                ),
                (
                    "ideal_share_pct",
                    models.DecimalField(
                        decimal_places=4,
                        max_digits=7,
                        validators=[
                            django.core.validators.MinValueValidator(Decimal("0")),
                            django.core.validators.MaxValueValidator(Decimal("100")),
                        ],
                        verbose_name="идеални части (%)",
                    ),
                ),
                (
                    "residents_count",
                    models.PositiveSmallIntegerField(default=0, verbose_name="брой обитатели"),
                ),
                ("is_active", models.BooleanField(default=True, verbose_name="активен")),
                ("note", models.TextField(blank=True, default="", verbose_name="бележка")),
                (
                    "entrance",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="units",
                        to="registry.entrance",
                        verbose_name="вход",
                    ),
                ),
            ],
            options={
                "verbose_name": "обект",
                "verbose_name_plural": "обекти",
                "ordering": ["entrance__building__name", "entrance__name", "floor", "number"],
                "constraints": [
                    models.UniqueConstraint(
                        fields=("entrance", "number"), name="registry_unit_unique_number"
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("area_m2__gt", 0)), name="registry_unit_area_positive"
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            ("ideal_share_pct__gte", 0), ("ideal_share_pct__lte", 100)
                        ),
                        name="registry_unit_share_range",
                    ),
                ],
            },
        ),
        migrations.CreateModel(
            name="Occupancy",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                (
                    "role",
                    models.CharField(
                        choices=[
                            ("owner", "Собственик"),
                            ("tenant", "Наемател"),
                            ("resident", "Обитател"),
                        ],
                        max_length=20,
                        verbose_name="роля",
                    ),
                ),
                ("valid_from", models.DateField(verbose_name="от")),
                (
                    "valid_to",
                    models.DateField(
                        blank=True, help_text="Празно = и до днес.", null=True, verbose_name="до"
                    ),
                ),
                (
                    "fee_exempt",
                    models.BooleanField(default=False, verbose_name="освободен от такси"),
                ),
                (
                    "fee_exempt_reason",
                    models.CharField(
                        blank=True,
                        default="",
                        max_length=300,
                        verbose_name="причина за освобождаване",
                    ),
                ),
                ("note", models.TextField(blank=True, default="", verbose_name="бележка")),
                (
                    "person",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="occupancies",
                        to="registry.person",
                        verbose_name="лице",
                    ),
                ),
                (
                    "unit",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="occupancies",
                        to="registry.unit",
                        verbose_name="обект",
                    ),
                ),
            ],
            options={
                "verbose_name": "заемане",
                "verbose_name_plural": "заемания",
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(
                            ("valid_to__isnull", True),
                            ("valid_to__gte", models.F("valid_from")),
                            _connector="OR",
                        ),
                        name="registry_occupancy_period_order",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            ("fee_exempt", False),
                            models.Q(("fee_exempt_reason", ""), _negated=True),
                            _connector="OR",
                        ),
                        name="registry_occupancy_exempt_reason",
                    ),
                ],
            },
        ),
    ]
