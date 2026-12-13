from decimal import Decimal

from django import forms
from django.urls import reverse
from django.utils import timezone

from apps.billing.models import Period
from apps.registry.models import Building, Unit

from .models import Payment, ReceiptSettings


class UnitChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return f"{obj.entrance.building} – {obj}"


class PaymentAdminForm(forms.ModelForm):
    unit = UnitChoiceField(
        queryset=Unit.objects.select_related("entrance__building"), label="Обект"
    )
    amount = forms.DecimalField(
        label="Сума", max_digits=12, decimal_places=2, min_value=Decimal("0.01")
    )

    class Meta:
        model = Payment
        fields = (
            "building",
            "unit",
            "paid_on",
            "amount",
            "method",
            "payer_name",
            "payer",
            "reference",
            "note",
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["unit"].widget.attrs["data-unit-due-url"] = reverse(
            "admin:payments_payment_unit_due"
        )


class CancelPaymentsForm(forms.Form):
    reason = forms.CharField(label="Причина за анулиране", max_length=300)


def single_building() -> Building | None:
    buildings = list(Building.objects.all()[:2])
    return buildings[0] if len(buildings) == 1 else None


class BuildingDateForm(forms.Form):
    building = forms.ModelChoiceField(queryset=Building.objects.all(), label="Сграда")
    as_of = forms.DateField(label="Към дата", widget=forms.DateInput(attrs={"type": "date"}))

    @classmethod
    def from_request(cls, data):
        if not data:
            return cls(initial={"building": single_building(), "as_of": timezone.localdate()})
        return cls(data)


class UnitDateForm(forms.Form):
    unit = UnitChoiceField(
        queryset=Unit.objects.select_related("entrance__building"), label="Обект"
    )
    as_of = forms.DateField(label="Към дата", widget=forms.DateInput(attrs={"type": "date"}))

    @classmethod
    def from_request(cls, data):
        if not data:
            return cls(initial={"as_of": timezone.localdate()})
        return cls(data)


class MonthForm(forms.Form):
    building = forms.ModelChoiceField(queryset=Building.objects.all(), label="Сграда")
    month = forms.CharField(label="Месец", widget=forms.TextInput(attrs={"type": "month"}))

    @classmethod
    def from_request(cls, data):
        if not data:
            return cls(
                initial={
                    "building": single_building(),
                    "month": f"{timezone.localdate():%Y-%m}",
                }
            )
        return cls(data)

    def clean_month(self):
        value = self.cleaned_data["month"]
        try:
            Period.parse(value)
        except ValueError as exc:
            raise forms.ValidationError(str(exc)) from None
        return value


class ReceiptSettingsForm(forms.ModelForm):
    class Meta:
        model = ReceiptSettings
        fields = ("building", "prefix", "start_year", "start_number")

