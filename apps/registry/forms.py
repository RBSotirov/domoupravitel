from django import forms
from django.core.exceptions import ValidationError
from django.forms import BaseInlineFormSet

from .importers import MAX_IMPORT_BYTES
from .models import periods_overlap


class UnitImportUploadForm(forms.Form):
    file = forms.FileField(label="CSV файл")

    def clean_file(self):
        upload = self.cleaned_data["file"]
        if upload.size > MAX_IMPORT_BYTES:
            raise ValidationError("Файлът е по-голям от 1 MB.")
        return upload


class OccupancyInlineFormSet(BaseInlineFormSet):
    def clean(self):
        super().clean()
        if any(self.errors):
            return
        seen: dict[tuple, list[tuple]] = {}
        for form in self.forms:
            data = getattr(form, "cleaned_data", None)
            if not data or data.get("DELETE"):
                continue
            unit = data.get("unit") or self.instance
            person = data.get("person")
            role = data.get("role")
            valid_from = data.get("valid_from")
            if not (person and role and valid_from):
                continue
            key = (getattr(unit, "pk", None), person.pk, role)
            period = (valid_from, data.get("valid_to"))
            for other in seen.setdefault(key, []):
                if periods_overlap(*period, *other):
                    raise ValidationError(f"Два реда за {person}/{role} се застъпват по период.")
            seen[key].append(period)
