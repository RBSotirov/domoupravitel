from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.http import HttpResponseNotAllowed
from django.shortcuts import redirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils import timezone
from django.utils.cache import add_never_cache_headers
from django.utils.decorators import method_decorator
from django.views.decorators.debug import sensitive_post_parameters
from unfold.decorators import display

from apps.adminui.bases import ModelAdmin, TabularInline
from apps.adminui.display import INVITATION_STATE_COLORS, datetime_column
from apps.notifications import config as email_config
from apps.notifications.models import OutgoingEmail
from apps.registry.admin import PersonAdmin
from apps.registry.models import Person

from . import emails, services
from .access import owned_units
from .models import Invitation, OwnerAccount
from .qr import qr_svg

STATE_LABELS = {
    "active": "активен",
    "used": "използван",
    "revoked": "отменен",
    "expired": "изтекъл",
}


class OwnerAccountInline(TabularInline):
    model = OwnerAccount
    extra = 0
    can_delete = False
    fields = ("user", "created_at")
    readonly_fields = ("user", "created_at")

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


# apps.accounts is installed after apps.registry, so registry's PersonAdmin is registered first.
admin.site.unregister(Person)


@admin.register(Person)
class AccountsPersonAdmin(PersonAdmin):
    list_display = (*PersonAdmin.list_display, "account")
    inlines = [*PersonAdmin.inlines, OwnerAccountInline]
    actions = ("create_invitation_action", "create_password_reset_action")

    @admin.display(description="Акаунт")
    def account(self, obj):
        account = OwnerAccount.objects.filter(person=obj).select_related("user").first()
        return account.user.get_username() if account else "—"

    def has_invite_permission(self, request):
        return request.user.has_perm("accounts.add_invitation")

    def _single_person(self, request, queryset):
        if queryset.count() != 1:
            self.message_user(request, "Изберете точно едно лице.", messages.ERROR)
            return None
        return queryset.get()

    @staticmethod
    def _email_unavailable(email_to: str) -> str:
        if not email_to:
            return "Лицето няма email."
        if not email_config.sending_available():
            return email_config.MESSAGES["no_smtp"]
        if not email_config.public_url():
            return email_config.MESSAGES["no_public_url"]
        return ""

    def _link_response(self, request, issued, person, url_name):
        link = request.build_absolute_uri(reverse(url_name, args=[issued.raw_token]))
        email_to = emails.link_email_target(issued.invitation)
        context = {
            **self.admin_site.each_context(request),
            "title": "Линк за еднократна употреба",
            "link": link,
            "qr": qr_svg(link),
            "expires_at": timezone.localtime(issued.invitation.expires_at),
            "person": person,
            "purpose": issued.invitation.get_purpose_display(),
            "purpose_code": issued.invitation.purpose,
            "raw_token": issued.raw_token,
            "person_id": person.pk,
            "email_to": email_to,
            "email_unavailable": self._email_unavailable(email_to),
        }
        response = TemplateResponse(request, "admin/accounts/invitation/link.html", context)
        add_never_cache_headers(response)
        response["Cache-Control"] = "no-store"
        response["Referrer-Policy"] = "no-referrer"
        return response

    @admin.action(description="Създай покана", permissions=["invite"])
    def create_invitation_action(self, request, queryset):
        person = self._single_person(request, queryset)
        if person is None:
            return None
        try:
            issued = services.create_invitation(person, created_by=request.user)
        except services.LinkError as exc:
            self.message_user(request, exc.message, messages.ERROR)
            return None
        return self._link_response(request, issued, person, "accounts:invite_token")

    @admin.action(description="Създай линк за нова парола", permissions=["invite"])
    def create_password_reset_action(self, request, queryset):
        person = self._single_person(request, queryset)
        if person is None:
            return None
        account = OwnerAccount.objects.filter(person=person).select_related("user").first()
        if account is None:
            self.message_user(request, services.LINK_MESSAGES["no_account"], messages.ERROR)
            return None
        try:
            issued = services.create_password_reset(account, created_by=request.user)
        except services.LinkError as exc:
            self.message_user(request, exc.message, messages.ERROR)
            return None
        return self._link_response(request, issued, person, "accounts:reset_token")

    def get_urls(self):
        custom = [
            path(
                "send-link/",
                self.admin_site.admin_view(self.send_link_view),
                name="accounts_person_send_link",
            ),
        ]
        return custom + super().get_urls()

    @method_decorator(sensitive_post_parameters("token"))
    def send_link_view(self, request):
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        if not self.has_invite_permission(request):
            raise PermissionDenied
        target = redirect("admin:registry_person_changelist")
        try:
            person_id = int(request.POST.get("person", ""))
            row = emails.send_link_email(
                request.POST.get("token", ""),
                request.POST.get("purpose", ""),
                person_id=person_id,
                by=request.user,
            )
        except ValueError:
            self.message_user(request, emails.LINK_EMAIL_MESSAGES["wrong_person"], messages.ERROR)
            return target
        except (emails.LinkEmailError, email_config.EmailConfigError) as exc:
            self.message_user(request, exc.message, messages.ERROR)
            return target
        if row.status == OutgoingEmail.Status.SENT:
            self.message_user(request, f"Писмото е изпратено до {row.to_email}.")
        elif row.status == OutgoingEmail.Status.PENDING:
            self.message_user(
                request, f"Писмото е в опашката за изпращане до {row.to_email}.", messages.INFO
            )
        else:
            self.message_user(
                request,
                f"Изпращането не успя ({row.last_error}). Генерирайте нов линк.",
                messages.ERROR,
            )
        return target


invitation_created_column = datetime_column("created_at", "Създадена")
invitation_expires_column = datetime_column("expires_at", "Изтича")


@admin.register(Invitation)
class InvitationAdmin(ModelAdmin):
    list_display = (
        "person",
        "purpose",
        "email",
        invitation_created_column,
        invitation_expires_column,
        "state_label",
        "created_by",
    )
    list_filter = ("purpose",)
    search_fields = ("person__full_name", "email")
    list_select_related = ("person", "created_by")
    exclude = ("token_hash",)
    actions = ("revoke_action",)

    def get_readonly_fields(self, request, obj=None):
        fields = [f.name for f in self.model._meta.fields if f.editable and f.name != "id"]
        return [*fields, "created_at"]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_revoke_permission(self, request):
        return request.user.has_perm("accounts.change_invitation")

    @display(description="Състояние", label=INVITATION_STATE_COLORS)
    def state_label(self, obj):
        state = obj.state()
        return state, STATE_LABELS[state]

    @admin.action(description="Отмени избраните покани", permissions=["revoke"])
    def revoke_action(self, request, queryset):
        revoked = sum(services.revoke(invitation, by=request.user) for invitation in queryset)
        self.message_user(request, f"Отменени линкове: {revoked}.")


@admin.register(OwnerAccount)
class OwnerAccountAdmin(ModelAdmin):
    fields = ("user", "person")
    list_display = ("user", "person", "units_count")
    search_fields = ("user__username", "user__email", "person__full_name")
    ordering = ("person__full_name",)
    list_select_related = ("user", "person")
    autocomplete_fields = ("user", "person")

    @admin.display(description="Текущи обекти")
    def units_count(self, obj):
        return owned_units(obj.user).count()
