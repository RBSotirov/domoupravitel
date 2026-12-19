import base64
import binascii

from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import redirect
from django.template.response import TemplateResponse
from django.urls import path, reverse

from apps.adminui.bases import ModelAdmin, TabularInline
from apps.adminui.display import date_column

from .forms import OccupancyInlineFormSet, UnitImportUploadForm
from .importers import import_units
from .models import Building, Entrance, Occupancy, Person, Unit
from .reports import ideal_share_report


class EntranceInline(TabularInline):
    model = Entrance
    extra = 0


class OccupancyInline(TabularInline):
    model = Occupancy
    formset = OccupancyInlineFormSet
    extra = 0


class UnitOccupancyInline(OccupancyInline):
    autocomplete_fields = ("person",)


class PersonOccupancyInline(OccupancyInline):
    autocomplete_fields = ("unit",)


@admin.register(Building)
class BuildingAdmin(ModelAdmin):
    list_display = ("name", "address", "eises_id", "ideal_shares")
    search_fields = ("name", "address")
    readonly_fields = ("ideal_shares",)
    inlines = [EntranceInline]
    change_form_template = "admin/registry/building/change_form.html"

    @admin.display(description="Идеални части")
    def ideal_shares(self, obj):
        if obj is None or obj.pk is None:
            return "—"
        report = ideal_share_report(obj)
        text = f"{report.total} %"
        if report.ok:
            return f"{text} ✓"
        if report.diff > 0:
            return f"{text} ⚠ (липсват {report.diff})"
        return f"{text} ⚠ (над 100 с {-report.diff})"

    def get_urls(self):
        custom = [
            path(
                "<path:object_id>/import-units/",
                self.admin_site.admin_view(self.import_units_view),
                name="registry_building_import_units",
            ),
        ]
        return custom + super().get_urls()

    def _render_import(self, request, building, **extra):
        context = {
            **self.admin_site.each_context(request),
            "opts": self.model._meta,
            "original": building,
            "title": "Импорт на обекти от CSV",
            **extra,
        }
        return TemplateResponse(request, "admin/registry/building/import_units.html", context)

    def import_units_view(self, request, object_id):
        building = self.get_object(request, object_id)
        if building is None:
            raise Http404("Няма такава сграда.")
        if not (
            self.has_change_permission(request, building)
            and request.user.has_perms(
                (
                    "registry.add_unit",
                    "registry.change_unit",
                    "registry.add_entrance",
                )
            )
        ):
            raise PermissionDenied

        form = UnitImportUploadForm()
        if request.method == "POST":
            action = request.POST.get("action")
            if action == "preview":
                form = UnitImportUploadForm(request.POST, request.FILES)
                if form.is_valid():
                    data = form.cleaned_data["file"].read()
                    result = import_units(building, data, dry_run=True)
                    if not result.ok:
                        return self._render_import(
                            request, building, form=UnitImportUploadForm(), errors=result.errors
                        )
                    payload = base64.b64encode(data).decode("ascii")
                    return self._render_import(
                        request, building, form=form, result=result, payload=payload
                    )
            elif action == "confirm":
                try:
                    data = base64.b64decode(request.POST.get("payload", ""), validate=True)
                except (binascii.Error, ValueError):
                    messages.error(request, "Невалидни данни за импорт, качете файла отново.")
                else:
                    result = import_units(building, data, dry_run=False)
                    if result.ok:
                        report = result.share_report
                        messages.success(
                            request,
                            f"Импортирани: {result.created} нови, {result.updated} обновени, "
                            f"{result.unchanged} без промяна. Идеални части: {report.total} % "
                            f"({'✓' if report.ok else '⚠'}).",
                        )
                        url = reverse("admin:registry_building_change", args=[building.pk])
                        return redirect(url)
                    return self._render_import(
                        request, building, form=UnitImportUploadForm(), errors=result.errors
                    )
        return self._render_import(request, building, form=form)


@admin.register(Entrance)
class EntranceAdmin(ModelAdmin):
    list_display = ("name", "building")
    list_filter = ("building",)
    search_fields = ("name", "building__name")
    list_select_related = ("building",)


@admin.register(Unit)
class UnitAdmin(ModelAdmin):
    list_display = (
        "number",
        "entrance",
        "floor",
        "kind",
        "area_m2",
        "ideal_share_pct",
        "residents_count",
        "is_active",
    )
    list_filter = ("entrance__building", "entrance", "floor", "kind", "is_active")
    search_fields = ("number", "entrance__name")
    list_select_related = ("entrance__building",)
    inlines = [UnitOccupancyInline]


@admin.register(Person)
class PersonAdmin(ModelAdmin):
    list_display = ("full_name", "email", "phone")
    search_fields = ("full_name", "email", "phone")
    inlines = [PersonOccupancyInline]


valid_from_column = date_column("valid_from", "Валидно от")
valid_to_column = date_column("valid_to", "Валидно до")


@admin.register(Occupancy)
class OccupancyAdmin(ModelAdmin):
    list_display = ("unit", "person", "role", valid_from_column, valid_to_column, "fee_exempt")
    ordering = ("unit__entrance__building__name", "unit__number", "-valid_from")
    list_filter = ("role", "fee_exempt", "unit__entrance")
    search_fields = ("unit__number", "person__full_name")
    autocomplete_fields = ("unit", "person")
    list_select_related = ("unit__entrance", "person")
