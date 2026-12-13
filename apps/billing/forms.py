from django import forms

from apps.registry.models import Building, Unit

from .models import ChargeType, Period, Scope


class ChargeTypeAdminForm(forms.ModelForm):
    kinds = forms.TypedMultipleChoiceField(
        label="Видове обекти",
        choices=Unit.Kind.choices,
        required=False,
        widget=forms.CheckboxSelectMultiple,
    )

    class Meta:
        model = ChargeType
        fields = (
            "building",
            "name",
            "fund",
            "is_active",
            "frequency",
            "amount_mode",
            "method",
            "amount",
            "scope",
            "entrance",
            "kinds",
            "min_floor",
            "units",
            "excluded_units",
            "exclusion_reason",
            "valid_from",
            "valid_to",
            "due_day",
            "due_date",
            "decision_date",
            "decision_file",
            "note",
        )

    def clean(self):
        cleaned = super().clean()
        building = cleaned.get("building")
        scope = cleaned.get("scope")
        units = cleaned.get("units")
        excluded = cleaned.get("excluded_units")
        if building is not None:
            for field, selected in (("units", units), ("excluded_units", excluded)):
                for unit in selected or []:
                    if unit.entrance.building_id != building.pk:
                        self.add_error(field, f"Обект {unit} е от друга сграда.")
        if scope == Scope.MANUAL and not units:
            self.add_error("units", "Изберете поне един обект.")
        if scope and scope != Scope.MANUAL and units:
            self.add_error("units", "Важи само при обхват „Избрани обекти“.")
        if excluded and not (cleaned.get("exclusion_reason") or "").strip():
            self.add_error("exclusion_reason", "Посочете причина за изключването.")
        return cleaned


class GenerateChargesForm(forms.Form):
    building = forms.ModelChoiceField(queryset=Building.objects.all(), label="Сграда")
    month = forms.CharField(label="Месец", widget=forms.TextInput(attrs={"type": "month"}))

    def clean_month(self):
        value = self.cleaned_data["month"]
        try:
            Period.parse(value)
        except ValueError as exc:
            raise forms.ValidationError(str(exc)) from None
        return value
