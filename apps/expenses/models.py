from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import FileExtensionValidator
from django.db import models
from django.db.models import Q
from django.utils import timezone

from apps.billing.models import MONEY, Fund
from apps.registry.models import Building

MAX_DOCUMENT_BYTES = 10 * 1024 * 1024


def validate_document_size(file) -> None:
    if file.size > MAX_DOCUMENT_BYTES:
        raise ValidationError("Файлът е по-голям от 10 MB.")


class ExpenseMethod(models.TextChoices):
    CASH = "cash", "В брой"
    BANK = "bank", "Банков превод"


class ExpenseCategory(models.Model):
    # Global across buildings: categories such as ток or почистване are generic.
    name = models.CharField("име", max_length=100, unique=True)
    is_active = models.BooleanField("активна", default=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "категория разход"
        verbose_name_plural = "категории разходи"

    def __str__(self) -> str:
        return self.name


class Expense(models.Model):
    building = models.ForeignKey(
        Building,
        on_delete=models.PROTECT,
        related_name="expenses",
        verbose_name="сграда",
    )
    fund = models.ForeignKey(
        Fund,
        on_delete=models.PROTECT,
        related_name="expenses",
        verbose_name="фонд",
    )
    category = models.ForeignKey(
        ExpenseCategory,
        on_delete=models.PROTECT,
        related_name="expenses",
        verbose_name="категория",
    )
    spent_on = models.DateField("дата на разхода")
    amount = models.DecimalField("сума", **MONEY)
    supplier = models.CharField("доставчик", max_length=200, blank=True, default="")
    description = models.TextField("описание")
    document_number = models.CharField("№ на документ", max_length=100, blank=True, default="")
    document_file = models.FileField(
        "документ",
        upload_to="expenses/%Y/%m/",
        blank=True,
        validators=[
            FileExtensionValidator(["pdf", "jpg", "jpeg", "png"]),
            validate_document_size,
        ],
    )
    method = models.CharField(
        "начин на плащане",
        max_length=10,
        choices=ExpenseMethod.choices,
        default=ExpenseMethod.BANK,
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        related_name="+",
        verbose_name="въведено от",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    is_cancelled = models.BooleanField("анулиран", default=False)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        related_name="+",
    )
    cancel_reason = models.CharField("причина за анулиране", max_length=300, blank=True, default="")

    class Meta:
        ordering = ["-spent_on", "-pk"]
        verbose_name = "разход"
        verbose_name_plural = "разходи"
        permissions = [("cancel_expense", "Може да анулира разходи")]
        indexes = [models.Index(fields=["building", "spent_on"], name="expenses_exp_bld_spent")]
        constraints = [
            models.CheckConstraint(
                condition=Q(amount__gt=0), name="expenses_expense_amount_positive"
            ),
            models.CheckConstraint(
                condition=Q(is_cancelled=False)
                | (Q(cancelled_at__isnull=False) & ~Q(cancel_reason="")),
                name="expenses_expense_cancel_complete",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.spent_on:%d.%m.%Y} – {self.category} – {self.amount} €"

    def clean(self) -> None:
        if self.pk is not None:
            return
        errors: dict[str, str] = {}
        if self.amount is not None and self.amount <= 0:
            errors["amount"] = "Сумата трябва да е по-голяма от 0."
        if self.fund_id and self.building_id and self.fund.building_id != self.building_id:
            errors["fund"] = "Фондът е на друга сграда."
        if self.spent_on is not None:
            if self.spent_on > timezone.localdate():
                errors["spent_on"] = "Датата на разхода не може да е в бъдещето."
            else:
                from .services import ExpenseError, check_period_open

                try:
                    check_period_open(self.spent_on, lock=False)
                except ExpenseError as exc:
                    errors["spent_on"] = str(exc)
        if errors:
            raise ValidationError(errors)


class FundOpeningBalance(models.Model):
    # TODO: the real opening amounts are entered by the treasurer and are never invented.
    fund = models.OneToOneField(
        Fund,
        on_delete=models.PROTECT,
        related_name="opening_balance",
        verbose_name="фонд",
    )
    as_of = models.DateField("към дата")
    amount = models.DecimalField(
        "сума",
        **MONEY,
        help_text="Салдото на фонда към датата на старт на системата. Може да е отрицателно.",
    )
    note = models.TextField("бележка", blank=True, default="")

    class Meta:
        verbose_name = "начално салдо на фонд"
        verbose_name_plural = "начални салда на фондове"

    def __str__(self) -> str:
        return f"{self.fund} – {self.amount} € към {self.as_of:%d.%m.%Y}"

    def clean(self) -> None:
        if self.as_of is None:
            return
        from .services import ExpenseError, check_period_open

        dates = {self.as_of}
        if self.pk is not None:
            stored = FundOpeningBalance.objects.filter(pk=self.pk).values_list("as_of", flat=True)
            dates.update(stored)
        try:
            for on in sorted(dates):
                check_period_open(on, lock=False, what="началното салдо не може да се променя")
        except ExpenseError as exc:
            raise ValidationError({"as_of": str(exc)}) from None


class ReportSettings(models.Model):
    # TODO: whether to show debtors is a decision of the ОС, so the default is off.
    building = models.OneToOneField(
        Building,
        on_delete=models.PROTECT,
        related_name="report_settings",
        verbose_name="сграда",
    )
    show_debtor_units = models.BooleanField(
        "Отчетът за входа показва обектите с просрочие",
        default=False,
        help_text="Само номера на обекти и суми, без имена.",
    )

    class Meta:
        verbose_name = "настройки на отчетите"
        verbose_name_plural = "настройки на отчетите"

    def __str__(self) -> str:
        return f"Отчети – {self.building}"
