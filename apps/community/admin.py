from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Case, IntegerField, Value, When
from django.http import Http404
from django.shortcuts import redirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils import timezone
from django.utils.html import format_html
from unfold.decorators import display

from apps.adminui.bases import ModelAdmin, TabularInline
from apps.adminui.display import (
    ANNOUNCEMENT_STATE_COLORS,
    ISSUE_STATUS_COLORS,
    REPAIR_STATUS_COLORS,
    datetime_column,
    money_column,
    status_column,
)
from apps.billing.services import BillingError, PreviewStaleError
from apps.expenses.models import Expense
from apps.notifications.config import public_url

from . import notifications, services
from .files import serve_upload
from .forms import (
    AnnouncementAdminForm,
    IssueAdminForm,
    RepairAdminForm,
    RepairAllocationForm,
)
from .models import (
    Announcement,
    Issue,
    IssueStatusChange,
    Repair,
    RepairStatusChange,
)

NO_PUBLIC_URL_WARNING = "Писмата не са изпратени: липсва DJANGO_PUBLIC_URL."


def _warn_no_public_url(request):
    if not public_url():
        messages.warning(request, NO_PUBLIC_URL_WARNING)


STATE_LABELS = {"draft": "Чернова", "published": "Публикувана", "expired": "Изтекла"}


class AnnouncementStateFilter(admin.SimpleListFilter):
    title = "статус"
    parameter_name = "state"

    def lookups(self, request, model_admin):
        return list(STATE_LABELS.items())

    def queryset(self, request, queryset):
        now = timezone.now()
        if self.value() == "draft":
            return queryset.filter(published_at__isnull=True)
        if self.value() == "published":
            return queryset.visible(now)
        if self.value() == "expired":
            return queryset.filter(published_at__isnull=False, expires_at__lte=now)
        return queryset


published_at_column = datetime_column("published_at", "Публикувана на")
expires_at_column = datetime_column("expires_at", "Изтича на")


@admin.register(Announcement)
class AnnouncementAdmin(ModelAdmin):
    form = AnnouncementAdminForm
    list_display = (
        "title",
        "building",
        "state_label",
        "is_pinned",
        published_at_column,
        expires_at_column,
    )
    list_filter = ("building", AnnouncementStateFilter)
    search_fields = ("title",)
    list_select_related = ("building",)
    actions = ("publish",)

    def get_fields(self, request, obj=None):
        fields = list(AnnouncementAdminForm.Meta.fields)
        if obj is None:
            return fields
        # A read-only FileField would render its /media/ URL; attachment_link covers it.
        if not self.has_change_permission(request, obj):
            fields.remove("attachment")
        return fields + ["attachment_link", "created_by"]

    def get_readonly_fields(self, request, obj=None):
        return ("attachment_link", "created_by") if obj else ()

    @display(description="Статус", label=ANNOUNCEMENT_STATE_COLORS)
    def state_label(self, obj):
        state = obj.state(timezone.now())
        return state, STATE_LABELS[state]

    @admin.display(description="Прикачен файл")
    def attachment_link(self, obj):
        if obj is None or not obj.attachment:
            return "—"
        url = reverse("admin:community_announcement_attachment", args=[obj.pk])
        return format_html('<a href="{}" target="_blank">Файл</a>', url)

    @admin.action(description="Публикувай избраните обяви")
    def publish(self, request, queryset):
        published, skipped = services.publish_announcements(queryset, now=timezone.now())
        messages.success(request, f"Публикувани: {published}.")
        if skipped:
            messages.warning(request, f"Пропуснати (вече изтекли): {skipped}.")
        if published:
            _warn_no_public_url(request)

    def save_model(self, request, obj, form, change):
        previous = None
        if change:
            previous = (
                Announcement.objects.select_for_update()
                .filter(pk=obj.pk)
                .values_list("published_at", flat=True)
                .first()
            )
        else:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)
        if obj.published_at is not None and previous is None:
            transaction.on_commit(lambda: notifications.announcement_published(obj))
            _warn_no_public_url(request)

    def get_urls(self):
        custom = [
            path(
                "<path:object_id>/attachment/",
                self.admin_site.admin_view(self.attachment_view),
                name="community_announcement_attachment",
            ),
        ]
        return custom + super().get_urls()

    def attachment_view(self, request, object_id):
        if not self.has_view_permission(request):
            raise PermissionDenied
        announcement = self.get_object(request, object_id)
        if announcement is None or not announcement.attachment:
            raise Http404("Няма такъв файл.")
        return serve_upload(announcement.attachment, download_name=f"announcement-{object_id}")


class RepairStatusChangeInline(TabularInline):
    model = RepairStatusChange
    extra = 0
    fields = ("changed_at", "from_status", "to_status", "changed_by", "note")
    readonly_fields = fields

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class IssueStatusChangeInline(RepairStatusChangeInline):
    model = IssueStatusChange


repair_status_column = status_column("status", "Статус", REPAIR_STATUS_COLORS)
estimated_cost_column = money_column("estimated_cost", "Прогнозна цена")
actual_cost_column = money_column("actual_cost", "Реална цена")


@admin.register(Repair)
class RepairAdmin(ModelAdmin):
    form = RepairAdminForm
    list_display = (
        "title",
        "building",
        repair_status_column,
        estimated_cost_column,
        "linked_total",
        actual_cost_column,
        "is_public",
        "charge_type_link",
    )
    list_filter = ("building", "status", "is_public")
    search_fields = ("title", "description")
    list_select_related = ("building", "charge_type")
    filter_horizontal = ("expenses",)
    inlines = (RepairStatusChangeInline,)
    actions = ("allocate_selected",)

    def get_fields(self, request, obj=None):
        fields = [*RepairAdminForm.Meta.fields, "status_note", "source_issue"]
        if obj is None:
            return fields
        return [*fields, "expenses_summary", "charge_type_link", "created_by"]

    def get_readonly_fields(self, request, obj=None):
        if obj is None:
            return ()
        readonly = ["expenses_summary", "charge_type_link", "created_by"]
        if obj.charge_type_id:
            readonly += ["building", "fund"]
        return readonly

    def get_form(self, request, obj=None, change=False, **kwargs):
        form = super().get_form(request, obj, change=change, **kwargs)
        if "expenses" in form.base_fields:
            expenses = Expense.objects.filter(is_cancelled=False)
            if obj is not None:
                expenses = expenses.filter(building=obj.building, fund=obj.fund)
            form.base_fields["expenses"].queryset = expenses
        if request.GET.get("from_issue") and "description" in form.base_fields:
            form.base_fields[
                "description"
            ].help_text = (
                "Проверете описанието за лични данни — ремонтът се вижда от собствениците."
            )
        return form

    def has_delete_permission(self, request, obj=None):
        if obj is not None and obj.charge_type_id:
            return False
        return super().has_delete_permission(request, obj)

    def get_changeform_initial_data(self, request):
        initial = super().get_changeform_initial_data(request)
        issue = None
        if request.GET.get("from_issue", "").isdigit():
            issue = Issue.objects.filter(pk=int(request.GET["from_issue"])).first()
        if issue is not None:
            initial.update(
                building=issue.building_id,
                title=issue.title,
                description=f"{issue.description}\n\nМясто: {issue.location}",
                source_issue=issue.pk,
            )
        return initial

    @admin.display(description="Свързани разходи")
    def linked_total(self, obj):
        return f"{obj.linked_expenses_total} € от {obj.estimated_cost} €"

    @admin.display(description="Свързани разходи спрямо прогнозната цена")
    def expenses_summary(self, obj):
        summary = services.linked_expenses_summary(obj)
        return (
            f"Свързани разходи {summary['total']} € от прогнозни {summary['estimated']} € "
            f"(остават {summary['remaining']} €)"
        )

    @admin.display(description="Задължение")
    def charge_type_link(self, obj):
        if obj is None or not obj.charge_type_id:
            return "—"
        url = reverse("admin:billing_chargetype_change", args=[obj.charge_type_id])
        return format_html('<a href="{}">{}</a>', url, obj.charge_type)

    def save_model(self, request, obj, form, change):
        note = form.cleaned_data.get("status_note", "")
        services.save_repair(obj, user=request.user, note=note, created=not change)
        source_issue = form.cleaned_data.get("source_issue")
        if not change and source_issue:
            services.link_issue_to_repair(source_issue, obj)

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        services.check_repair_expenses(form.instance)

    def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
        try:
            return super().changeform_view(request, object_id, form_url, extra_context)
        except services.CommunityError as exc:
            messages.error(request, str(exc))
            return redirect(request.get_full_path())

    @admin.action(description="Разпредели като задължение")
    def allocate_selected(self, request, queryset):
        if queryset.count() != 1:
            messages.error(request, "Изберете точно един ремонт.")
            return None
        return redirect("admin:community_repair_allocate", queryset.get().pk)

    def get_urls(self):
        custom = [
            path(
                "<path:object_id>/allocate/",
                self.admin_site.admin_view(self.allocate_view),
                name="community_repair_allocate",
            ),
        ]
        return custom + super().get_urls()

    def _render_allocate(self, request, repair, form=None, **extra):
        context = {
            **self.admin_site.each_context(request),
            "opts": self.model._meta,
            "title": "Разпредели като задължение",
            "repair": repair,
            "form": form,
            **extra,
        }
        return TemplateResponse(request, "admin/community/repair/allocate.html", context)

    def _preview(self, request, repair, form, warning=""):
        try:
            preview = services.preview_repair_allocation(repair, form.to_params())
        except (BillingError, services.CommunityError) as exc:
            return self._render_allocate(request, repair, form, error=str(exc))
        hidden = [(name, v) for name in form.fields for v in request.POST.getlist(name)]
        return self._render_allocate(
            request, repair, form, preview=preview, hidden=hidden, warning=warning
        )

    def allocate_view(self, request, object_id):
        user = request.user
        if not (
            user.has_perm("community.change_repair")
            and user.has_perm("billing.add_chargetype")
            and user.has_perm("billing.add_charge")
        ):
            raise PermissionDenied
        repair = self.get_object(request, object_id)
        if repair is None:
            raise Http404("Няма такъв ремонт.")
        try:
            services.check_allocatable(repair)
        except services.CommunityError as exc:
            return self._render_allocate(request, repair, error=str(exc))
        action = request.POST.get("action") if request.method == "POST" else None
        if action not in ("preview", "confirm"):
            form = RepairAllocationForm(repair, initial=services.allocation_defaults(repair))
            return self._render_allocate(request, repair, form)
        form = RepairAllocationForm(repair, request.POST)
        if not form.is_valid():
            return self._render_allocate(request, repair, form)
        if action == "preview":
            return self._preview(request, repair, form)
        params = form.to_params()
        try:
            result = services.confirm_repair_allocation(
                repair.pk,
                params,
                user=user,
                expected_fingerprint=request.POST.get("fingerprint", ""),
            )
        except PreviewStaleError as exc:
            return self._preview(request, repair, form, warning=str(exc))
        except (BillingError, services.CommunityError) as exc:
            return self._render_allocate(request, repair, form, error=str(exc))
        messages.success(
            request,
            f"Създадени задължения: {result.created} за {params.month:02d}.{params.year}, "
            f"общо {result.total} €.",
        )
        return redirect("admin:community_repair_change", repair.pk)


issue_status_column = status_column("status", "Статус", ISSUE_STATUS_COLORS)
issue_created_column = datetime_column("created_at", "Подаден на")


@admin.register(Issue)
class IssueAdmin(ModelAdmin):
    form = IssueAdminForm
    list_display = (
        "title",
        "building",
        "unit",
        "location",
        issue_status_column,
        issue_created_column,
        "repair",
    )
    list_filter = ("building", "status")
    search_fields = ("title", "description", "location", "unit__number")
    list_select_related = ("building", "unit__entrance", "repair")
    inlines = (IssueStatusChangeInline,)
    actions = ("create_repair",)
    READONLY = (
        "building",
        "unit",
        "location",
        "title",
        "description",
        "submitted_by",
        "created_at",
        "photo_link",
    )

    def get_queryset(self, request):
        is_new = Case(
            When(status=Issue.Status.NEW, then=Value(0)),
            default=Value(1),
            output_field=IntegerField(),
        )
        # Not super().get_queryset(): it orders by get_ordering() before the annotation exists.
        qs = self.model._default_manager.get_queryset().annotate(is_new=is_new)
        return qs.order_by(*self.get_ordering(request))

    def get_ordering(self, request):
        # Not the `ordering` attribute: an annotation name there fails system check admin.E033.
        return ("is_new", "-created_at", "-pk")

    def get_fields(self, request, obj=None):
        return [*self.READONLY, "status", "status_note", "public_reply", "staff_note", "repair"]

    def get_readonly_fields(self, request, obj=None):
        return self.READONLY

    def has_add_permission(self, request):
        return False

    @admin.display(description="Снимка")
    def photo_link(self, obj):
        if obj is None or not obj.photo:
            return "—"
        url = reverse("admin:community_issue_photo", args=[obj.pk])
        return format_html('<a href="{}" target="_blank">Снимка</a>', url)

    def save_model(self, request, obj, form, change):
        note = form.cleaned_data.get("status_note", "")
        if services.save_issue_status(obj, user=request.user, note=note) is not None:
            _warn_no_public_url(request)

    @admin.action(description="Създай ремонт от сигнала")
    def create_repair(self, request, queryset):
        if queryset.count() != 1 or queryset.filter(repair__isnull=False).exists():
            messages.error(request, "Изберете точно един сигнал без ремонт.")
            return None
        url = reverse("admin:community_repair_add")
        return redirect(f"{url}?from_issue={queryset.get().pk}")

    def get_urls(self):
        custom = [
            path(
                "<path:object_id>/photo/",
                self.admin_site.admin_view(self.photo_view),
                name="community_issue_photo",
            ),
        ]
        return custom + super().get_urls()

    def photo_view(self, request, object_id):
        if not self.has_view_permission(request):
            raise PermissionDenied
        issue = self.get_object(request, object_id)
        if issue is None or not issue.photo:
            raise Http404("Няма такъв файл.")
        return serve_upload(issue.photo, download_name=f"issue-{object_id}")
