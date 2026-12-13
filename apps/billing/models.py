import calendar
from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import connection, models
from django.db.models import F, Q

from apps.registry.models import Building, Entrance, Unit

# Starting names only, used by `create_default_funds` and `seed_demo`.
DEFAULT_FUND_NAMES = ("Поддръжка", "Ремонт и обновяване", "Аварии")

MONEY = {"max_digits": 12, "decimal_places": 2}


class Fund(models.Model):
    building = models.ForeignKey(
        Building,
        on_delete=models.PROTECT,
        related_name="funds",
        verbose_name="сграда",
    )
    name = models.CharField("име", max_length=200)
    description = models.TextField("описание", blank=True, default="")
    is_active = models.BooleanField("активен", default=True)
    # TODO: законов минимум за фонд „Ремонт и обновяване“ (чл. 50 ЗУЕС) — не е
    # кодиран, въвежда се тук, когато бъде потвърден.
    min_monthly_per_unit = models.DecimalField(
        "минимална месечна вноска на обект",
        **MONEY,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0"))],
        help_text="Минимална месечна вноска на обект. Само предупреждение.",
    )

    class Meta:
        ordering = ["building__name", "name"]
        verbose_name = "фонд"
        verbose_name_plural = "фондове"
        constraints = [
            models.UniqueConstraint(fields=["building", "name"], name="billing_fund_unique_name"),
        ]

    def __str__(self) -> str:
        return self.name

    def clean(self) -> None:
        if self.pk is None:
            return
        funds = Fund.objects.select_for_update() if connection.in_atomic_block else Fund.objects
        stored = funds.filter(pk=self.pk).values_list("building_id", flat=True).first()
        if stored is not None and stored != self.building_id and self.charge_types.exists():
            raise ValidationError(
                {"building": "Фондът има видове задължения; сградата не може да се смени."}
            )


class Frequency(models.TextChoices):
    MONTHLY = "monthly", "Месечно"
    QUARTERLY = "quarterly", "На 3 месеца"
    SEMIANNUAL = "semiannual", "На 6 месеца"
    YEARLY = "yearly", "Годишно"
    ONCE = "once", "Еднократно"


# Months per cycle; `once` is absent. Kept out of the TextChoices body on purpose.
FREQUENCY_MONTHS = {
    Frequency.MONTHLY: 1,
    Frequency.QUARTERLY: 3,
    Frequency.SEMIANNUAL: 6,
    Frequency.YEARLY: 12,
}


class AmountMode(models.TextChoices):
    RATE = "rate", "Ставка на обект"
    TOTAL = "total", "Обща сума за разпределяне"


class Method(models.TextChoices):
    PER_UNIT = "per_unit", "Фиксирана сума на обект"
    EQUAL = "equal", "Поравно"
    PER_RESIDENT = "per_resident", "На обитател"
    PER_M2 = "per_m2", "На кв. м"
    IDEAL_SHARE = "ideal_share", "По идеални части"


ALLOWED_METHODS = {
    AmountMode.RATE: {Method.PER_UNIT, Method.PER_RESIDENT, Method.PER_M2},
    AmountMode.TOTAL: {Method.EQUAL, Method.PER_RESIDENT, Method.PER_M2, Method.IDEAL_SHARE},
}


class Scope(models.TextChoices):
    ALL = "all", "Всички активни обекти"
    FILTER = "filter", "По условие"
    MANUAL = "manual", "Избрани обекти"


def is_month_end(d: date) -> bool:
    return d.day == calendar.monthrange(d.year, d.month)[1]


class ChargeType(models.Model):
    Frequency = Frequency
    AmountMode = AmountMode
    Method = Method
    Scope = Scope

    building = models.ForeignKey(
        Building,
        on_delete=models.PROTECT,
        related_name="charge_types",
        verbose_name="сграда",
    )
    name = models.CharField("име", max_length=200)
    fund = models.ForeignKey(
        Fund,
        on_delete=models.PROTECT,
        related_name="charge_types",
        verbose_name="фонд",
    )
    is_active = models.BooleanField("активен", default=True)
    frequency = models.CharField("периодичност", max_length=20, choices=Frequency.choices)
    amount_mode = models.CharField("вид сума", max_length=10, choices=AmountMode.choices)
    method = models.CharField("метод", max_length=20, choices=Method.choices)
    amount = models.DecimalField("сума", **MONEY, validators=[MinValueValidator(Decimal("0.01"))])
    scope = models.CharField("обхват", max_length=10, choices=Scope.choices, default=Scope.ALL)
    entrance = models.ForeignKey(
        Entrance,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="вход",
    )
    kinds = models.JSONField("видове обекти", default=list, blank=True)
    min_floor = models.SmallIntegerField(
        "от етаж", null=True, blank=True, help_text="1 = без партера"
    )
    units = models.ManyToManyField(
        Unit,
        blank=True,
        related_name="manual_charge_types",
        verbose_name="избрани обекти",
    )
    excluded_units = models.ManyToManyField(
        Unit,
        blank=True,
        related_name="excluded_from_charge_types",
        verbose_name="изключени обекти",
    )
    exclusion_reason = models.CharField("причина за изключване", max_length=300, blank=True)
    valid_from = models.DateField("валиден от")
    valid_to = models.DateField(
        "валиден до",
        null=True,
        blank=True,
        help_text="Последният ден на месеца. Празно = без край.",
    )
    due_day = models.PositiveSmallIntegerField(
        "ден на падеж",
        null=True,
        blank=True,
        validators=[MinValueValidator(1), MaxValueValidator(28)],
    )
    due_date = models.DateField("дата на падеж", null=True, blank=True)
    decision_date = models.DateField("дата на решението", null=True, blank=True)
    decision_file = models.FileField(
        "файл с решението", upload_to="billing/decisions/%Y/", blank=True
    )
    note = models.TextField("бележка", blank=True, default="")

    class Meta:
        ordering = ["building__name", "name", "valid_from"]
        verbose_name = "вид задължение"
        verbose_name_plural = "видове задължения"
        constraints = [
            models.CheckConstraint(
                condition=Q(amount__gt=0), name="billing_chargetype_amount_positive"
            ),
            models.CheckConstraint(
                condition=Q(valid_to__isnull=True) | Q(valid_to__gte=F("valid_from")),
                name="billing_chargetype_period_order",
            ),
            models.CheckConstraint(
                condition=(
                    Q(amount_mode="rate", method__in=["per_m2", "per_resident", "per_unit"])
                    | Q(
                        amount_mode="total",
                        method__in=["equal", "ideal_share", "per_m2", "per_resident"],
                    )
                ),
                name="billing_chargetype_method_mode",
            ),
            models.CheckConstraint(
                condition=Q(due_day__isnull=True) | Q(due_day__gte=1, due_day__lte=28),
                name="billing_chargetype_due_day_range",
            ),
        ]

    def __str__(self) -> str:
        return self.name

    LOCKED_MESSAGES = {
        "fund": "Има начисления; смяната на фонда ще промени историята.",
    }
    LOCKED_DEFAULT = "Има начисления по този вид. Затворете го с „валиден до“ и създайте нов."
    LOCKED_FIELDS = (
        "fund",
        "building",
        "frequency",
        "amount_mode",
        "method",
        "amount",
        "valid_from",
    )

    def clean(self) -> None:
        errors: dict[str, str] = {}
        if self.fund_id and self.building_id:
            # Pairs with the lock in Fund.clean: re-read the fund's building under lock.
            funds = Fund.objects.select_for_update() if connection.in_atomic_block else Fund.objects
            fund_building = funds.filter(pk=self.fund_id).values_list("building_id", flat=True)
            if fund_building.first() != self.building_id:
                errors["fund"] = "Фондът е на друга сграда."
        if self.entrance_id and self.building_id and self.entrance.building_id != self.building_id:
            errors["entrance"] = "Входът е на друга сграда."
        if self.amount_mode and self.method:
            allowed = ALLOWED_METHODS.get(self.amount_mode)
            if allowed is not None and self.method not in allowed:
                errors["method"] = (
                    f"Метод „{self.get_method_display()}“ не е допустим при "
                    f"„{self.get_amount_mode_display()}“."
                )
        if self.frequency:
            if self.frequency != Frequency.ONCE and not self.due_day:
                errors["due_day"] = "Задължителен за периодични задължения."
            if self.frequency == Frequency.ONCE and not self.due_date:
                errors["due_date"] = "Задължителна за еднократно задължение."
        if self.valid_from and self.valid_to:
            if self.valid_to < self.valid_from:
                errors["valid_to"] = "Крайната дата не може да е преди началната."
            elif not is_month_end(self.valid_to):
                errors["valid_to"] = (
                    "Посочете последния ден на месеца (начисляването е за цели месеци)."
                )
        if self.scope != Scope.FILTER:
            only_filter = "Важи само при обхват „По условие“."
            if self.entrance_id:
                errors.setdefault("entrance", only_filter)
            if self.kinds:
                errors.setdefault("kinds", only_filter)
            if self.min_floor is not None:
                errors.setdefault("min_floor", only_filter)
        if self.kinds:
            valid_kinds = set(Unit.Kind.values)
            if not isinstance(self.kinds, list) or any(k not in valid_kinds for k in self.kinds):
                errors["kinds"] = "Невалиден вид обект."
        if self.pk and not errors:
            self._check_history(errors)
        if errors:
            raise ValidationError(errors)

    def _check_history(self, errors: dict[str, str]) -> None:
        if connection.in_atomic_block:
            # Pairs with the lock taken by generate_charges (admin wraps clean+save in atomic).
            locked = ChargeType.objects.select_for_update()
            stored = locked.filter(pk=self.pk).order_by("pk").first()
        else:
            stored = ChargeType.objects.filter(pk=self.pk).first()
        if stored is None or not stored.charges.exists():
            return
        for name in self.LOCKED_FIELDS:
            attr = f"{name}_id" if name in ("fund", "building") else name
            if getattr(self, attr) != getattr(stored, attr):
                errors[name] = self.LOCKED_MESSAGES.get(name, self.LOCKED_DEFAULT)
        if self.valid_to:
            last = (
                stored.charges.order_by("-period__year", "-period__month")
                .values_list("period__year", "period__month")
                .first()
            )
            end = self.valid_to.year * 12 + self.valid_to.month - 1
            if last and last[0] * 12 + last[1] - 1 > end:
                errors["valid_to"] = f"Има начисления за {last[1]:02d}.{last[0]}."


class Period(models.Model):
    year = models.PositiveSmallIntegerField(
        "година", validators=[MinValueValidator(2000), MaxValueValidator(2100)]
    )
    month = models.PositiveSmallIntegerField(
        "месец", validators=[MinValueValidator(1), MaxValueValidator(12)]
    )
    is_closed = models.BooleanField("затворен", default=False)

    class Meta:
        ordering = ["-year", "-month"]
        verbose_name = "период"
        verbose_name_plural = "периоди"
        constraints = [
            models.UniqueConstraint(fields=["year", "month"], name="billing_period_unique_month"),
            models.CheckConstraint(
                condition=Q(month__gte=1, month__lte=12), name="billing_period_month_range"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.month:02d}.{self.year}"

    @property
    def first_day(self) -> date:
        return date(self.year, self.month, 1)

    @property
    def last_day(self) -> date:
        return date(self.year, self.month, calendar.monthrange(self.year, self.month)[1])

    @property
    def index(self) -> int:
        return self.year * 12 + self.month - 1

    @classmethod
    def parse(cls, value: str) -> tuple[int, int]:
        error = ValueError(f"Невалиден месец „{value}“, очаква се YYYY-MM.")
        parts = (value or "").strip().split("-")
        if len(parts) != 2 or not all(p.isascii() and p.isdigit() for p in parts):
            raise error
        if len(parts[0]) != 4 or len(parts[1]) not in (1, 2):
            raise error
        year, month = int(parts[0]), int(parts[1])
        if not (2000 <= year <= 2100 and 1 <= month <= 12):
            raise error
        return year, month


class Charge(models.Model):
    unit = models.ForeignKey(
        Unit, on_delete=models.PROTECT, related_name="charges", verbose_name="обект"
    )
    period = models.ForeignKey(
        Period, on_delete=models.PROTECT, related_name="charges", verbose_name="период"
    )
    charge_type = models.ForeignKey(
        ChargeType,
        on_delete=models.PROTECT,
        related_name="charges",
        verbose_name="вид задължение",
    )
    amount = models.DecimalField("сума", **MONEY)
    due_date = models.DateField("падеж")
    basis = models.CharField("основание", max_length=255)
    created_at = models.DateTimeField("създадено", auto_now_add=True)

    class Meta:
        ordering = [
            "-period__year",
            "-period__month",
            "unit__entrance__name",
            "unit__floor",
            "unit__number",
        ]
        verbose_name = "задължение"
        verbose_name_plural = "задължения"
        constraints = [
            models.UniqueConstraint(
                fields=["unit", "period", "charge_type"], name="billing_charge_unique"
            ),
            models.CheckConstraint(condition=Q(amount__gte=0), name="billing_charge_amount_nonneg"),
        ]

    def __str__(self) -> str:
        return f"{self.unit} – {self.period} – {self.charge_type}"
