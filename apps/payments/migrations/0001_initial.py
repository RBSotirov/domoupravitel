import django.core.validators
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("billing", "0001_initial"),
        ("registry", "0001_initial"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="Payment",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("paid_on", models.DateField(verbose_name="дата на плащане")),
                (
                    "amount",
                    models.DecimalField(decimal_places=2, max_digits=12, verbose_name="сума"),
                ),
                (
                    "method",
                    models.CharField(
                        choices=[
                            ("cash", "В брой"),
                            ("bank", "Банков превод"),
                            ("other", "Друго"),
                        ],
                        default="cash",
                        max_length=10,
                        verbose_name="начин",
                    ),
                ),
                (
                    "payer_name",
                    models.CharField(
                        blank=True, default="", max_length=200, verbose_name="платил (име)"
                    ),
                ),
                (
                    "reference",
                    models.CharField(
                        blank=True,
                        default="",
                        max_length=100,
                        verbose_name="референция на превода",
                    ),
                ),
                ("note", models.TextField(blank=True, default="", verbose_name="бележка")),
                (
                    "receipt_year",
                    models.PositiveSmallIntegerField(blank=True, editable=False, null=True),
                ),
                (
                    "receipt_seq",
                    models.PositiveIntegerField(blank=True, editable=False, null=True),
                ),
                (
                    "receipt_number",
                    models.CharField(
                        blank=True,
                        default="",
                        editable=False,
                        max_length=40,
                        verbose_name="№ разписка",
                    ),
                ),
                (
                    "created_at",
                    models.DateTimeField(auto_now_add=True, verbose_name="въведено на"),
                ),
                ("is_cancelled", models.BooleanField(default=False, verbose_name="анулирано")),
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
                        related_name="payments",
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
                    "payer",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="payments",
                        to="registry.person",
                        verbose_name="платил (лице)",
                    ),
                ),
                (
                    "unit",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="payments",
                        to="registry.unit",
                        verbose_name="обект",
                    ),
                ),
            ],
            options={
                "verbose_name": "плащане",
                "verbose_name_plural": "плащания",
                "ordering": ["-paid_on", "-pk"],
                "permissions": [("cancel_payment", "Може да анулира плащания")],
            },
        ),
        migrations.CreateModel(
            name="PaymentAllocation",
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
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "charge",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="allocations",
                        to="billing.charge",
                        verbose_name="задължение",
                    ),
                ),
                (
                    "payment",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="allocations",
                        to="payments.payment",
                        verbose_name="плащане",
                    ),
                ),
            ],
            options={
                "verbose_name": "разпределение",
                "verbose_name_plural": "разпределения",
                "ordering": ["charge__due_date", "pk"],
            },
        ),
        migrations.CreateModel(
            name="ReceiptSettings",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                (
                    "prefix",
                    models.CharField(
                        blank=True,
                        default="",
                        help_text="Например „КВ-“.",
                        max_length=20,
                        verbose_name="префикс",
                    ),
                ),
                (
                    "start_year",
                    models.PositiveSmallIntegerField(
                        blank=True,
                        help_text="Годината, за която важи началният номер.",
                        null=True,
                        verbose_name="година на кочана",
                    ),
                ),
                (
                    "start_number",
                    models.PositiveIntegerField(
                        default=1,
                        help_text=(
                            "Важи само за годината на кочана; всяка друга година започва от 1."
                        ),
                        validators=[django.core.validators.MinValueValidator(1)],
                        verbose_name="начален номер",
                    ),
                ),
                (
                    "building",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="receipt_settings",
                        to="registry.building",
                        verbose_name="сграда",
                    ),
                ),
            ],
            options={
                "verbose_name": "настройки на разписки",
                "verbose_name_plural": "настройки на разписки",
            },
        ),
        migrations.AddConstraint(
            model_name="payment",
            constraint=models.CheckConstraint(
                condition=models.Q(("amount__gt", 0)), name="payments_payment_amount_positive"
            ),
        ),
        migrations.AddConstraint(
            model_name="payment",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("method", "cash"),
                        ("receipt_seq__isnull", False),
                        ("receipt_year__isnull", False),
                        models.Q(("receipt_number", ""), _negated=True),
                    ),
                    models.Q(
                        models.Q(("method", "cash"), _negated=True),
                        ("receipt_seq__isnull", True),
                        ("receipt_year__isnull", True),
                        ("receipt_number", ""),
                    ),
                    _connector="OR",
                ),
                name="payments_payment_receipt_only_cash",
            ),
        ),
        migrations.AddConstraint(
            model_name="payment",
            constraint=models.UniqueConstraint(
                fields=("building", "receipt_year", "receipt_seq"),
                name="payments_payment_receipt_unique_seq",
            ),
        ),
        migrations.AddConstraint(
            model_name="payment",
            constraint=models.UniqueConstraint(
                condition=models.Q(("receipt_number", ""), _negated=True),
                fields=("building", "receipt_number"),
                name="payments_payment_receipt_unique_number",
            ),
        ),
        migrations.AddConstraint(
            model_name="payment",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("is_cancelled", False),
                    models.Q(
                        ("cancelled_at__isnull", False),
                        models.Q(("cancel_reason", ""), _negated=True),
                    ),
                    _connector="OR",
                ),
                name="payments_payment_cancel_complete",
            ),
        ),
        migrations.AddConstraint(
            model_name="paymentallocation",
            constraint=models.CheckConstraint(
                condition=models.Q(("amount__gt", 0)), name="payments_allocation_amount_positive"
            ),
        ),
        migrations.AddConstraint(
            model_name="paymentallocation",
            constraint=models.UniqueConstraint(
                fields=("payment", "charge"), name="payments_allocation_unique"
            ),
        ),
    ]
