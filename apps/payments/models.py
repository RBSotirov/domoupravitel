from datetime import date

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q
from django.utils import timezone

from apps.billing.models import MONEY, Charge
from apps.registry.models import Building, Person, Unit


def allocation_date(paid_on: date, period_year: int, period_month: int) -> date:
    """The day money reaches a fund: the payment date, or the first day of a later period."""
    return max(paid_on, date(period_year, period_month, 1))


class PaymentMethod(models.TextChoices):
    CASH = "cash", "В брой"
    BANK = "bank", "Банков превод"
    OTHER = "other", "Друго"


class Payment(models.Model):
    building = models.ForeignKey(
        Building,
        on_delete=models.PROTECT,
        related_name="payments",
        verbose_name="сграда",
    )
    unit = models.ForeignKey(
        Unit,
        on_delete=models.PROTECT,
        related_name="payments",
        verbose_name="обект",
    )
    paid_on = models.DateField("дата на плащане")
    amount = models.DecimalField("сума", **MONEY)
    method = models.CharField(
        "начин", max_length=10, choices=PaymentMethod.choices, default=PaymentMethod.CASH
    )
    payer_name = models.CharField("платил (име)", max_length=200, blank=True, default="")
    payer = models.ForeignKey(
        Person,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="payments",
        verbose_name="платил (лице)",
    )
    reference = models.CharField("референция на превода", max_length=100, blank=True, default="")
    note = models.TextField("бележка", blank=True, default="")
    receipt_year = models.PositiveSmallIntegerField(null=True, blank=True, editable=False)
    receipt_seq = models.PositiveIntegerField(null=True, blank=True, editable=False)
    receipt_number = models.CharField(
        "№ разписка", max_length=40, blank=True, default="", editable=False
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        related_name="+",
        verbose_name="въведено от",
    )
    created_at = models.DateTimeField("въведено на", auto_now_add=True)
    is_cancelled = models.BooleanField("анулирано", default=False)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        related_name="+",
    )
    cancel_reason = models.CharField("причина за анулиране", max_length=300, blank=True, default="")

    class Meta:
        ordering = ["-paid_on", "-pk"]
        verbose_name = "плащане"
        verbose_name_plural = "плащания"
        permissions = [("cancel_payment", "Може да анулира плащания")]
        constraints = [
            models.CheckConstraint(
                condition=Q(amount__gt=0), name="payments_payment_amount_positive"
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        method="cash",
                        receipt_seq__isnull=False,
                        receipt_year__isnull=False,
                    )
                    & ~Q(receipt_number="")
                )
                | (
                    ~Q(method="cash")
                    & Q(receipt_seq__isnull=True, receipt_year__isnull=True)
                    & Q(receipt_number="")
                ),
                name="payments_payment_receipt_only_cash",
            ),
            models.UniqueConstraint(
                fields=["building", "receipt_year", "receipt_seq"],
                name="payments_payment_receipt_unique_seq",
            ),
            models.UniqueConstraint(
                fields=["building", "receipt_number"],
                condition=~Q(receipt_number=""),
                name="payments_payment_receipt_unique_number",
            ),
            models.CheckConstraint(
                condition=Q(is_cancelled=False)
                | (Q(cancelled_at__isnull=False) & ~Q(cancel_reason="")),
                name="payments_payment_cancel_complete",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.paid_on:%d.%m.%Y} – {self.unit} – {self.amount} €"

    @property
    def payer_display(self) -> str:
        return self.payer_name or (self.payer.full_name if self.payer_id else "")

    def clean(self) -> None:
        if self.pk is not None:
            return
        errors: dict[str, str] = {}
        if self.amount is not None and self.amount <= 0:
            errors["amount"] = "Сумата трябва да е по-голяма от 0."
        if self.unit_id and self.building_id:
            if self.unit.entrance.building_id != self.building_id:
                errors["unit"] = "Обектът е от друга сграда."
        if self.paid_on is not None:
            if self.paid_on > timezone.localdate():
                errors["paid_on"] = "Датата на плащане не може да е в бъдещето."
            else:
                from .services import PaymentError, check_period_open

                try:
                    check_period_open(self.paid_on, lock=False)
                except PaymentError as exc:
                    errors["paid_on"] = str(exc)
        if errors:
            raise ValidationError(errors)


class PaymentAllocation(models.Model):
    payment = models.ForeignKey(
        Payment,
        on_delete=models.CASCADE,
        related_name="allocations",
        verbose_name="плащане",
    )
    charge = models.ForeignKey(
        Charge,
        on_delete=models.PROTECT,
        related_name="allocations",
        verbose_name="задължение",
    )
    amount = models.DecimalField("сума", **MONEY)
    allocated_on = models.DateField("дата на разпределяне")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["charge__due_date", "pk"]
        verbose_name = "разпределение"
        verbose_name_plural = "разпределения"
        constraints = [
            models.CheckConstraint(
                condition=Q(amount__gt=0), name="payments_allocation_amount_positive"
            ),
            models.UniqueConstraint(
                fields=["payment", "charge"], name="payments_allocation_unique"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.payment_id} → {self.charge_id}: {self.amount} €"

    def save(self, *args, **kwargs):
        if self.allocated_on is None:
            period = self.charge.period
            self.allocated_on = allocation_date(self.payment.paid_on, period.year, period.month)
        super().save(*args, **kwargs)


class ReceiptSettings(models.Model):
    building = models.OneToOneField(
        Building,
        on_delete=models.PROTECT,
        related_name="receipt_settings",
        verbose_name="сграда",
    )
    prefix = models.CharField(
        "префикс", max_length=20, blank=True, default="", help_text="Например „КВ-“."
    )
    start_year = models.PositiveSmallIntegerField(
        "година на кочана",
        null=True,
        blank=True,
        help_text="Годината, за която важи началният номер.",
    )
    start_number = models.PositiveIntegerField(
        "начален номер",
        default=1,
        validators=[MinValueValidator(1)],
        help_text="Важи само за годината на кочана; всяка друга година започва от 1.",
    )

    class Meta:
        verbose_name = "настройки на разписки"
        verbose_name_plural = "настройки на разписки"

    def __str__(self) -> str:
        return f"Разписки – {self.building}"

    def clean(self) -> None:
        if self.start_number and self.start_number > 1 and not self.start_year:
            raise ValidationError(
                {"start_year": "Посочете годината, за която важи началният номер."}
            )

