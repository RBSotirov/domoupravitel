from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import FileExtensionValidator, MinValueValidator
from django.db import models
from django.db.models import F, Q
from django.utils import timezone

from apps.billing.models import MONEY, ChargeType, Fund
from apps.expenses.models import Expense, validate_document_size
from apps.registry.models import Building, Unit

from .uploads import announcement_path, issue_photo_path
from .validators import validate_upload_signature

USER = settings.AUTH_USER_MODEL


class AnnouncementQuerySet(models.QuerySet):
    def visible(self, now):
        return self.filter(published_at__isnull=False, published_at__lte=now).filter(
            Q(expires_at__isnull=True) | Q(expires_at__gt=now)
        )


class Announcement(models.Model):
    building = models.ForeignKey(
        Building,
        on_delete=models.PROTECT,
        related_name="announcements",
        verbose_name="сграда",
    )
    title = models.CharField("заглавие", max_length=200)
    body = models.TextField("текст", help_text="Обикновен текст, без HTML.")
    is_pinned = models.BooleanField("закачена", default=False)
    published_at = models.DateTimeField(
        "публикувана на", null=True, blank=True, help_text="Празно = чернова."
    )
    expires_at = models.DateTimeField("изтича на", null=True, blank=True)
    attachment = models.FileField(
        "прикачен файл",
        upload_to=announcement_path,
        blank=True,
        validators=[
            FileExtensionValidator(["pdf", "jpg", "jpeg", "png"]),
            validate_document_size,
            validate_upload_signature,
        ],
    )
    created_by = models.ForeignKey(
        USER,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="създадена от",
    )
    created_at = models.DateTimeField("създадена", auto_now_add=True)
    updated_at = models.DateTimeField("променена", auto_now=True)

    objects = AnnouncementQuerySet.as_manager()

    class Meta:
        ordering = ["-is_pinned", "-published_at", "-pk"]
        verbose_name = "обява"
        verbose_name_plural = "обяви"
        constraints = [
            models.CheckConstraint(
                condition=Q(published_at__isnull=True)
                | Q(expires_at__isnull=True)
                | Q(expires_at__gt=F("published_at")),
                name="community_announcement_expiry_after_publish",
            ),
        ]

    def __str__(self) -> str:
        return self.title

    def state(self, now) -> str:
        if self.published_at is None:
            return "draft"
        if self.expires_at is not None and self.expires_at <= now:
            return "expired"
        return "published"

    def clean(self) -> None:
        if self.published_at and self.expires_at and self.expires_at <= self.published_at:
            raise ValidationError({"expires_at": "Изтичането трябва да е след публикуването."})


class Repair(models.Model):
    class Status(models.TextChoices):
        PROPOSED = "proposed", "предложен"
        APPROVED = "approved", "одобрен"
        IN_PROGRESS = "in_progress", "в изпълнение"
        DONE = "done", "завършен"
        CANCELLED = "cancelled", "отказан"

    building = models.ForeignKey(
        Building,
        on_delete=models.PROTECT,
        related_name="repairs",
        verbose_name="сграда",
    )
    title = models.CharField("заглавие", max_length=200)
    description = models.TextField("описание", blank=True)
    status = models.CharField(
        "статус", max_length=20, choices=Status.choices, default=Status.PROPOSED
    )
    estimated_cost = models.DecimalField(
        "прогнозна цена", **MONEY, validators=[MinValueValidator(Decimal("0"))]
    )
    actual_cost = models.DecimalField(
        "реална цена",
        **MONEY,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0"))],
    )
    fund = models.ForeignKey(
        Fund, on_delete=models.PROTECT, related_name="repairs", verbose_name="фонд"
    )
    contractor = models.CharField("изпълнител", max_length=200, blank=True)
    decision_date = models.DateField("дата на решението", null=True, blank=True)
    decision_note = models.TextField(
        "решение",
        blank=True,
        help_text="TODO: правилата по ЗУЕС (кой решава и с какво мнозинство) — свободен текст.",
    )
    started_on = models.DateField("начало", null=True, blank=True)
    finished_on = models.DateField("край", null=True, blank=True)
    is_public = models.BooleanField(
        "видим за собствениците",
        default=True,
        help_text="Вътрешните бележки и изпълнителят никога не се показват.",
    )
    charge_type = models.ForeignKey(
        ChargeType,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="repairs",
        verbose_name="вид задължение",
    )
    expenses = models.ManyToManyField(
        Expense, blank=True, related_name="repairs", verbose_name="свързани разходи"
    )
    created_by = models.ForeignKey(
        USER,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="създаден от",
    )
    created_at = models.DateTimeField("създаден", auto_now_add=True)
    updated_at = models.DateTimeField("променен", auto_now=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        verbose_name = "ремонт"
        verbose_name_plural = "ремонти"
        constraints = [
            models.CheckConstraint(
                condition=Q(estimated_cost__gte=0), name="community_repair_estimated_nonneg"
            ),
            models.CheckConstraint(
                condition=Q(actual_cost__isnull=True) | Q(actual_cost__gte=0),
                name="community_repair_actual_nonneg",
            ),
        ]

    def __str__(self) -> str:
        return self.title

    def clean(self) -> None:
        errors: dict[str, str] = {}
        if self.building_id and self.fund_id and self.fund.building_id != self.building_id:
            errors["fund"] = "Фондът е от друга сграда."
        if self.started_on and self.finished_on and self.finished_on < self.started_on:
            errors["finished_on"] = "Краят не може да е преди началото."
        if errors:
            raise ValidationError(errors)

    @property
    def linked_expenses_total(self) -> Decimal:
        total = self.expenses.filter(is_cancelled=False).aggregate(total=models.Sum("amount"))
        return (total["total"] or Decimal("0")).quantize(Decimal("0.01"))


class StatusChange(models.Model):
    from_status = models.CharField("от", max_length=20, blank=True)
    to_status = models.CharField("към", max_length=20)
    changed_by = models.ForeignKey(
        USER,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="променил",
    )
    changed_at = models.DateTimeField("кога", default=timezone.now)
    note = models.TextField("бележка", blank=True, help_text="Вътрешна, не се показва.")

    class Meta:
        abstract = True
        ordering = ["changed_at", "pk"]


class RepairStatusChange(StatusChange):
    repair = models.ForeignKey(
        Repair, on_delete=models.CASCADE, related_name="status_changes", verbose_name="ремонт"
    )

    class Meta(StatusChange.Meta):
        verbose_name = "промяна на статус на ремонт"
        verbose_name_plural = "история на статуса"

    def __str__(self) -> str:
        return f"{self.from_status or '—'} → {self.to_status}"


class Issue(models.Model):
    class Status(models.TextChoices):
        NEW = "new", "нов"
        IN_PROGRESS = "in_progress", "в работа"
        RESOLVED = "resolved", "решен"
        REJECTED = "rejected", "отхвърлен"

    building = models.ForeignKey(
        Building,
        on_delete=models.PROTECT,
        related_name="issues",
        verbose_name="сграда",
    )
    unit = models.ForeignKey(
        Unit,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="issues",
        verbose_name="обект",
        help_text="Празно = обща част.",
    )
    location = models.CharField("място", max_length=200)
    title = models.CharField("заглавие", max_length=200)
    description = models.TextField("описание")
    photo = models.FileField(
        "снимка",
        upload_to=issue_photo_path,
        blank=True,
        validators=[
            FileExtensionValidator(["jpg", "jpeg", "png"]),
            validate_document_size,
            validate_upload_signature,
        ],
    )
    status = models.CharField("статус", max_length=20, choices=Status.choices, default=Status.NEW)
    submitted_by = models.ForeignKey(
        USER,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="submitted_issues",
        verbose_name="подаден от",
    )
    staff_note = models.TextField("вътрешна бележка", blank=True)
    public_reply = models.TextField("отговор към подателя", blank=True)
    repair = models.ForeignKey(
        Repair,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="issues",
        verbose_name="ремонт",
    )
    created_at = models.DateTimeField("подаден", auto_now_add=True)
    updated_at = models.DateTimeField("променен", auto_now=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        verbose_name = "сигнал"
        verbose_name_plural = "сигнали"

    def __str__(self) -> str:
        return self.title

    def clean(self) -> None:
        if not self.building_id:
            return
        errors: dict[str, str] = {}
        if self.unit_id and self.unit.entrance.building_id != self.building_id:
            errors["unit"] = "Обектът е от друга сграда."
        if self.repair_id and self.repair.building_id != self.building_id:
            errors["repair"] = "Ремонтът е от друга сграда."
        if errors:
            raise ValidationError(errors)


class IssueStatusChange(StatusChange):
    issue = models.ForeignKey(
        Issue, on_delete=models.CASCADE, related_name="status_changes", verbose_name="сигнал"
    )

    class Meta(StatusChange.Meta):
        verbose_name = "промяна на статус на сигнал"
        verbose_name_plural = "история на статуса"

    def __str__(self) -> str:
        return f"{self.from_status or '—'} → {self.to_status}"
