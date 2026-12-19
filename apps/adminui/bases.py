"""The unfold admin base classes with Django's blank choice back.

unfold always passes `choices=db_field.get_choices(include_blank=db_field.blank)`, which drops the
blank option of a required choice field that has no default and preselects its first choice. Django
shows the blank option there, so a forgotten choice fails with "required" instead of being saved.
"""

from django.utils.translation import gettext_lazy as _
from unfold import admin as unfold_admin


class BlankChoiceMixin:
    def formfield_for_choice_field(self, db_field, request, **kwargs):
        if "choices" not in kwargs:
            # The condition of `Field.formfield` for a field with choices.
            include_blank = db_field.blank or not (db_field.has_default() or "initial" in kwargs)
            kwargs["choices"] = db_field.get_choices(
                include_blank=include_blank, blank_choice=[("", _("Select value"))]
            )
        return super().formfield_for_choice_field(db_field, request, **kwargs)


class ModelAdmin(BlankChoiceMixin, unfold_admin.ModelAdmin):
    pass


class TabularInline(BlankChoiceMixin, unfold_admin.TabularInline):
    pass
