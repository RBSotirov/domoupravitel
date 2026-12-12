from datetime import date
from decimal import Decimal

from django.core.exceptions import NON_FIELD_ERRORS, ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import connection, models
from django.db.models import F, Q


def periods_overlap(a_from: date, a_to: date | None, b_from: date, b_to: date | None) -> bool:
    """Inclusive date ranges; ``None`` as an end means open-ended."""
    return (b_to is None or a_from <= b_to) and (a_to is None or b_from <= a_to)


class Building(models.Model):
    name = models.CharField("име", max_length=200)
    address = models.CharField("адрес", max_length=300)
    eises_id = models.CharField("идентификатор в ЕИСЕС", max_length=64, blank=True, default="")
    note = models.TextField("бележка", blank=True, default="")

    class Meta:
        ordering = ["name"]
        verbose_name = "сграда"
        verbose_name_plural = "сгради"

    def __str__(self) -> str:
        return self.name


class Entrance(models.Model):
    building = models.ForeignKey(
        Building,
        on_delete=models.PROTECT,
        related_name="entrances",
        verbose_name="сграда",
    )
    name = models.CharField("име", max_length=50)
    note = models.TextField("бележка", blank=True, default="")

    class Meta:
        ordering = ["building__name", "name"]
        verbose_name = "вход"
        verbose_name_plural = "входове"
        constraints = [
            models.UniqueConstraint(
                fields=["building", "name"], name="registry_entrance_unique_name"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.building} – {self.name}"


class Unit(models.Model):
    class Kind(models.TextChoices):
        APARTMENT = "apartment", "Апартамент"
        GARAGE = "garage", "Гараж"
        SHOP = "shop", "Магазин"
        OFFICE = "office", "Офис"
        STORAGE = "storage", "Склад/мазе"
        OTHER = "other", "Друго"

    entrance = models.ForeignKey(
        Entrance,
        on_delete=models.PROTECT,
        related_name="units",
        verbose_name="вход",
    )
    number = models.CharField("номер", max_length=20)
    floor = models.SmallIntegerField("етаж", help_text="0 = партер, отрицателно = сутерен.")
    kind = models.CharField("вид", max_length=20, choices=Kind.choices)
    area_m2 = models.DecimalField(
        "площ (кв. м)",
        max_digits=8,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    ideal_share_pct = models.DecimalField(
        "идеални части (%)",
        max_digits=7,
        decimal_places=4,
        validators=[MinValueValidator(Decimal("0")), MaxValueValidator(Decimal("100"))],
    )
    residents_count = models.PositiveSmallIntegerField("брой обитатели", default=0)
    is_active = models.BooleanField("активен", default=True)
    note = models.TextField("бележка", blank=True, default="")

    class Meta:
        ordering = ["entrance__building__name", "entrance__name", "floor", "number"]
        verbose_name = "обект"
        verbose_name_plural = "обекти"
        constraints = [
            models.UniqueConstraint(
                fields=["entrance", "number"], name="registry_unit_unique_number"
            ),
            models.CheckConstraint(condition=Q(area_m2__gt=0), name="registry_unit_area_positive"),
            models.CheckConstraint(
                condition=Q(ideal_share_pct__gte=0, ideal_share_pct__lte=100),
                name="registry_unit_share_range",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.entrance.name} / {self.number}"

    def owners_on(self, on_date: date) -> models.QuerySet["Person"]:
        # Subquery, so role, unit and dates are all matched on the same occupancy row.
        return Person.objects.filter(
            pk__in=self.occupancies.owners().active_on(on_date).values("person_id")
        )


class Person(models.Model):
    full_name = models.CharField("име", max_length=200)
    email = models.EmailField("имейл", blank=True, default="")
    phone = models.CharField("телефон", max_length=50, blank=True, default="")
    note = models.TextField("бележка", blank=True, default="")

    class Meta:
        ordering = ["full_name"]
        verbose_name = "лице"
        verbose_name_plural = "лица"

    def __str__(self) -> str:
        return self.full_name


class OccupancyQuerySet(models.QuerySet):
    def active_on(self, on_date: date) -> "OccupancyQuerySet":
        return self.filter(valid_from__lte=on_date).filter(
            Q(valid_to__isnull=True) | Q(valid_to__gte=on_date)
        )

    def owners(self) -> "OccupancyQuerySet":
        return self.filter(role=Occupancy.Role.OWNER)


class Occupancy(models.Model):
    class Role(models.TextChoices):
        OWNER = "owner", "Собственик"
        TENANT = "tenant", "Наемател"
        RESIDENT = "resident", "Обитател"

    unit = models.ForeignKey(
        Unit,
        on_delete=models.PROTECT,
        related_name="occupancies",
        verbose_name="обект",
    )
    person = models.ForeignKey(
        Person,
        on_delete=models.PROTECT,
        related_name="occupancies",
        verbose_name="лице",
    )
    role = models.CharField("роля", max_length=20, choices=Role.choices)
    valid_from = models.DateField("от")
    valid_to = models.DateField("до", null=True, blank=True, help_text="Празно = и до днес.")
    fee_exempt = models.BooleanField("освободен от такси", default=False)
    fee_exempt_reason = models.CharField(
        "причина за освобождаване", max_length=300, blank=True, default=""
    )
    note = models.TextField("бележка", blank=True, default="")

    objects = OccupancyQuerySet.as_manager()

    class Meta:
        verbose_name = "заемане"
        verbose_name_plural = "заемания"
        constraints = [
            models.CheckConstraint(
                condition=Q(valid_to__isnull=True) | Q(valid_to__gte=F("valid_from")),
                name="registry_occupancy_period_order",
            ),
            models.CheckConstraint(
                condition=Q(fee_exempt=False) | ~Q(fee_exempt_reason=""),
                name="registry_occupancy_exempt_reason",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.person} – {self.get_role_display()} – {self.unit}"

    def clean(self) -> None:
        errors: dict[str, str] = {}
        if self.valid_from and self.valid_to and self.valid_to < self.valid_from:
            errors["valid_to"] = "Крайната дата не може да е преди началната."
        if self.fee_exempt and not (self.fee_exempt_reason or "").strip():
            errors["fee_exempt_reason"] = "Посочете причина за освобождаването."
        if self.unit_id and self.person_id and self.role and self.valid_from and not errors:
            if connection.in_atomic_block:
                # Serialize concurrent saves for the same unit (admin wraps clean+save in atomic).
                Unit.objects.select_for_update().filter(pk=self.unit_id).first()
            others = Occupancy.objects.filter(
                unit_id=self.unit_id, person_id=self.person_id, role=self.role
            ).exclude(pk=self.pk)
            if any(
                periods_overlap(self.valid_from, self.valid_to, o.valid_from, o.valid_to)
                for o in others
            ):
                errors[NON_FIELD_ERRORS] = (
                    f"{self.person} вече има запис като {self.get_role_display()} "
                    "за този обект за застъпващ се период."
                )
        if errors:
            raise ValidationError(errors)
