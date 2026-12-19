from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import redirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils import timezone

from apps.accounts.forms import OwnerMonthForm
from apps.adminui.bases import ModelAdmin
from apps.adminui.display import EMAIL_STATUS_COLORS, datetime_column, status_column
from apps.registry.admin import BuildingAdmin
from apps.registry.models import Building

from .models import OutgoingEmail
from .services import deliver
from .statements import StatementError, plan_statements, send_statements


created_at_column = datetime_column("created_at", "Създадено")
sent_at_column = datetime_column("sent_at", "Изпратено")
email_status_column = status_column("status", "Статус", EMAIL_STATUS_COLORS)


@admin.register(OutgoingEmail)
class OutgoingEmailAdmin(ModelAdmin):
    list_display = (
        created_at_column,
        "kind",
        email_status_column,
        "to_email",
        "subject",
        "attempts",
        sent_at_column,
    )
    list_filter = ("status", "kind")
    search_fields = ("to_email", "subject")
    actions = ("resend",)

    def get_readonly_fields(self, request, obj=None):
        return [field.name for field in self.model._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_resend_permission(self, request):
        return request.user.has_perm("notifications.change_outgoingemail")

    @admin.action(description="Изпрати отново избраните писма", permissions=["resend"])
    def resend(self, request, queryset):
        if queryset.filter(has_secret=True).exists():
            self.message_user(
                request,
                "Писмата с еднократен линк не се изпращат повторно — "
                "генерирайте нов линк от „Лица“.",
                messages.WARNING,
            )
        ids = list(
            queryset.filter(
                status__in=[OutgoingEmail.Status.PENDING, OutgoingEmail.Status.FAILED],
                has_secret=False,
            ).values_list("pk", flat=True)
        )
        result = deliver(ids, manual=True)
        self.message_user(
            request,
            f"Изпратени: {result.sent}, неуспешни: {result.failed}, пропуснати: {result.skipped}.",
        )


# apps.notifications is installed after apps.registry, so registry's BuildingAdmin is registered.
admin.site.unregister(Building)


@admin.register(Building)
class NotificationsBuildingAdmin(BuildingAdmin):
    change_form_template = "admin/notifications/building/change_form.html"

    def get_urls(self):
        custom = [
            path(
                "<path:object_id>/statements/",
                self.admin_site.admin_view(self.statements_view),
                name="notifications_building_statements",
            ),
        ]
        return custom + super().get_urls()

    def _render(self, request, building, **extra):
        context = {
            **self.admin_site.each_context(request),
            "opts": self.model._meta,
            "original": building,
            "title": "Месечни извлечения по email",
            **extra,
        }
        return TemplateResponse(request, "admin/notifications/building/statements.html", context)

    def statements_view(self, request, object_id):
        if not request.user.has_perm("notifications.send_statements"):
            raise PermissionDenied
        building = self.get_object(request, object_id)
        if building is None:
            raise Http404("Няма такава сграда.")
        today = timezone.localdate()
        action = request.POST.get("action") if request.method == "POST" else None
        if action not in ("preview", "confirm"):
            form = OwnerMonthForm(today=today, initial={"month": today.strftime("%Y-%m")})
            return self._render(request, building, form=form)
        form = OwnerMonthForm(request.POST, today=today)
        if not form.is_valid():
            return self._render(request, building, form=form)
        year, month = form.cleaned_data["month"]
        resend = bool(request.POST.get("resend"))
        try:
            if action == "preview":
                recipients = plan_statements(year, month, building=building, today=today)
                return self._render(
                    request, building, form=form, preview=True, recipients=recipients, resend=resend
                )
            run = send_statements(year, month, building=building, resend=resend, today=today)
        except StatementError as exc:
            return self._render(request, building, form=form, error=exc.message)
        messages.success(
            request,
            f"Изпратени: {run.delivered}, неуспешни: {run.failed}, "
            f"вече изпратени: {run.skipped_already}.",
        )
        return redirect(reverse("admin:registry_building_change", args=[building.pk]))
