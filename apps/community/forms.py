from datetime import date
from decimal import Decimal

from django import forms
from django.utils import timezone

from apps.accounts.access import owned_buildings, owned_units
from apps.billing.models import ALLOWED_METHODS, AmountMode, Method, Period, Scope
from apps.registry.models import Building, Entrance, Unit

from .models import Announcement, Issue, Repair
from .services import AllocationParams


class AnnouncementAdminForm(forms.ModelForm):
    class Meta:
        model = Announcement
        fields = (
            "building",
            "title",
            "body",
            "is_pinned",
            "published_at",
            "expires_at",
            "attachment",
        )
        widgets = {"attachment": forms.FileInput}

    def clean_published_at(self):
        value = self.cleaned_data.get("published_at")
        if value is not None and value > timezone.now():
            raise forms.ValidationError(
                "Насрочено публикуване не се поддържа — оставете празно "
                "или използвайте „Публикувай“."
            )
        return value


class RepairAdminForm(forms.ModelForm):
    status_note = forms.CharField(
        label="Бележка към смяната на статуса",
        required=False,
        widget=forms.Textarea(attrs={"rows": 2}),
    )
    source_issue = forms.IntegerField(required=False, widget=forms.HiddenInput)

    class Meta:
        model = Repair
        fields = (
            "building",
            "title",
            "description",
            "status",
            "estimated_cost",
            "actual_cost",
            "fund",
            "contractor",
            "decision_date",
            "decision_note",
            "started_on",
            "finished_on",
            "is_public",
            "expenses",
        )

    def clean(self):
        cleaned = super().clean()
        building = cleaned.get("building")
        fund = cleaned.get("fund")
        building_id = building.pk if building else self.instance.building_id
        fund_id = fund.pk if fund else self.instance.fund_id
        for expense in cleaned.get("expenses") or []:
            if (
                expense.building_id != building_id
                or expense.fund_id != fund_id
                or expense.is_cancelled
            ):
                self.add_error("expenses", f"Разход №{expense.pk} е от друга сграда или друг фонд.")
        return cleaned


class IssueAdminForm(forms.ModelForm):
    status_note = forms.CharField(
        label="Бележка към смяната на статуса",
        required=False,
        widget=forms.Textarea(attrs={"rows": 2}),
    )

    class Meta:
        model = Issue
        fields = ("status", "public_reply", "staff_note", "repair")

    def clean_repair(self):
        repair = self.cleaned_data.get("repair")
        if repair is not None and repair.building_id != self.instance.building_id:
            raise forms.ValidationError("Ремонтът е от друга сграда.")
        return repair


class RepairAllocationForm(forms.Form):
    amount = forms.DecimalField(
        label="Сума за разпределяне (€)",
        min_value=Decimal("0.01"),
        max_digits=12,
        decimal_places=2,
    )
    method = forms.ChoiceField(label="Метод", choices=())
    scope = forms.ChoiceField(label="Обхват", choices=Scope.choices)
    entrance = forms.ModelChoiceField(
        label="Вход", queryset=Entrance.objects.none(), required=False
    )
    kinds = forms.MultipleChoiceField(
        label="Видове обекти",
        choices=Unit.Kind.choices,
        required=False,
        widget=forms.CheckboxSelectMultiple,
    )
    min_floor = forms.IntegerField(label="От етаж", required=False)
    units = forms.ModelMultipleChoiceField(
        label="Избрани обекти", queryset=Unit.objects.none(), required=False
    )
    excluded_units = forms.ModelMultipleChoiceField(
        label="Изключени обекти", queryset=Unit.objects.none(), required=False
    )
    exclusion_reason = forms.CharField(
        label="Причина за изключване", max_length=300, required=False
    )
    month = forms.CharField(
        label="Месец на начисляване", widget=forms.TextInput(attrs={"type": "month"})
    )
    due_date = forms.DateField(label="Падеж", widget=forms.DateInput(attrs={"type": "date"}))

    def __init__(self, repair, data=None, initial=None):
        super().__init__(data, initial=initial)
        self.repair = repair
        methods = sorted(ALLOWED_METHODS[AmountMode.TOTAL])
        self.fields["method"].choices = [(m, Method(m).label) for m in methods]
        self.fields["entrance"].queryset = Entrance.objects.filter(building=repair.building)
        active = Unit.objects.filter(entrance__building=repair.building, is_active=True)
        self.fields["units"].queryset = active.select_related("entrance")
        self.fields["excluded_units"].queryset = active.select_related("entrance")

    def clean_month(self):
        value = self.cleaned_data["month"]
        try:
            Period.parse(value)
        except ValueError as exc:
            raise forms.ValidationError(str(exc)) from None
        return value

    def clean(self):
        cleaned = super().clean()
        scope = cleaned.get("scope")
        units = cleaned.get("units")
        if scope == Scope.MANUAL and not units:
            self.add_error("units", "Изберете поне един обект.")
        if scope and scope != Scope.MANUAL and units:
            self.add_error("units", "Важи само при обхват „Избрани обекти“.")
        if scope and scope != Scope.FILTER:
            only_filter = "Важи само при обхват „По условие“."
            for name in ("entrance", "kinds", "min_floor"):
                if cleaned.get(name) not in (None, "", []):
                    self.add_error(name, only_filter)
        if cleaned.get("excluded_units") and not (cleaned.get("exclusion_reason") or "").strip():
            self.add_error("exclusion_reason", "Посочете причина за изключването.")
        month, due = cleaned.get("month"), cleaned.get("due_date")
        if month and due:
            year, mon = Period.parse(month)
            if due < date(year, mon, 1):
                self.add_error("due_date", "Падежът не може да е преди първо число на месеца.")
        return cleaned

    def to_params(self) -> AllocationParams:
        data = self.cleaned_data
        year, month = Period.parse(data["month"])
        entrance = data.get("entrance")
        return AllocationParams(
            amount=data["amount"],
            method=data["method"],
            scope=data["scope"],
            entrance_id=entrance.pk if entrance else None,
            kinds=tuple(sorted(data.get("kinds") or [])),
            min_floor=data.get("min_floor"),
            unit_ids=tuple(sorted(u.pk for u in data.get("units") or [])),
            excluded_unit_ids=tuple(sorted(u.pk for u in data.get("excluded_units") or [])),
            exclusion_reason=(data.get("exclusion_reason") or "").strip(),
            year=year,
            month=month,
            due_date=data["due_date"],
        )


class OwnerIssueForm(forms.ModelForm):
    building = forms.ModelChoiceField(
        label="Сграда", queryset=Building.objects.none(), required=False
    )

    class Meta:
        model = Issue
        fields = ("unit", "location", "title", "description", "photo")
        labels = {"unit": "Обект", "photo": "Снимка (JPG или PNG, до 10 MB)"}

    field_order = ("building", "unit", "location", "title", "description", "photo")

    def __init__(self, user, *args, **kwargs):
        super().__init__(*args, **kwargs)
        buildings = owned_buildings(user)
        self.fields["building"].queryset = buildings
        self.single_building = None
        if buildings.count() == 1:
            self.single_building = buildings.first()
            self.fields["building"].widget = forms.HiddenInput()
            self.fields["building"].initial = self.single_building.pk
        unit_field = self.fields["unit"]
        unit_field.queryset = owned_units(user).select_related("entrance__building")
        unit_field.required = False
        unit_field.empty_label = "Обща част"

    def clean(self):
        cleaned = super().clean()
        unit = cleaned.get("unit")
        if unit is not None:
            building = unit.entrance.building
        else:
            building = cleaned.get("building") or self.single_building
            if building is None and "unit" not in self.errors:
                self.add_error("building", "Изберете сграда.")
        cleaned["building"] = building
        if building is not None:
            self.instance.building = building
        return cleaned
