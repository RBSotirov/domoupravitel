from decimal import Decimal

from django import forms
from django.utils import timezone

from apps.billing.models import Fund
from apps.payments.forms import single_building
from apps.registry.models import Building

from .models import Expense, ExpenseCategory, FundOpeningBalance, ReportSettings


class FundChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return f"{obj.building} – {obj}"


class ExpenseAdminForm(forms.ModelForm):
    fund = FundChoiceField(queryset=Fund.objects.select_related("building"), label="Фонд")
    amount = forms.DecimalField(
        label="Сума", max_digits=12, decimal_places=2, min_value=Decimal("0.01")
    )

    class Meta:
        model = Expense
        fields = (
            "building",
            "fund",
            "category",
            "spent_on",
            "amount",
            "method",
            "supplier",
            "description",
            "document_number",
            "document_file",
        )
        widgets = {"document_file": forms.FileInput}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["category"].queryset = ExpenseCategory.objects.filter(is_active=True)


class ExpenseChangeForm(forms.ModelForm):
    class Meta:
        model = Expense
        fields = ("supplier", "description", "document_number", "document_file")
        widgets = {"document_file": forms.FileInput}


class CancelExpensesForm(forms.Form):
    reason = forms.CharField(label="Причина за анулиране", max_length=300)


class DateRangeForm(forms.Form):
    building = forms.ModelChoiceField(queryset=Building.objects.all(), label="Сграда")
    date_from = forms.DateField(label="От дата", widget=forms.DateInput(attrs={"type": "date"}))
    date_to = forms.DateField(label="До дата", widget=forms.DateInput(attrs={"type": "date"}))

    @classmethod
    def from_request(cls, data):
        if not data:
            today = timezone.localdate()
            return cls(
                initial={
                    "building": single_building(),
                    "date_from": today.replace(day=1),
                    "date_to": today,
                }
            )
        return cls(data)

    def clean(self):
        cleaned = super().clean()
        date_from, date_to = cleaned.get("date_from"), cleaned.get("date_to")
        if date_from and date_to and date_from > date_to:
            raise forms.ValidationError("Началната дата е след крайната.")
        return cleaned


class FundOpeningBalanceForm(forms.ModelForm):
    fund = FundChoiceField(queryset=Fund.objects.select_related("building"), label="Фонд")

    class Meta:
        model = FundOpeningBalance
        fields = ("fund", "as_of", "amount", "note")


class ReportSettingsForm(forms.ModelForm):
    class Meta:
        model = ReportSettings
        fields = ("building", "show_debtor_units")
