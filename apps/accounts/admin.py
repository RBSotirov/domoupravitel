from django.contrib import admin, messages
from django.template.response import TemplateResponse
from django.urls import reverse
from django.utils import timezone
from django.utils.cache import add_never_cache_headers

from apps.registry.admin import PersonAdmin
from apps.registry.models import Person

from . import services
from .access import owned_units
from .models import Invitation, OwnerAccount
from .qr import qr_svg

STATE_LABELS = {
    "active": "активен",
    "used": "използван",
    "revoked": "отменен",
    "expired": "изтекъл",
}


class OwnerAccountInline(admin.TabularInline):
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

    def _link_response(self, request, issued, person, url_name):
        link = request.build_absolute_uri(reverse(url_name, args=[issued.raw_token]))
        context = {
            **self.admin_site.each_context(request),
            "title": "Линк за еднократна употреба",
            "link": link,
            "qr": qr_svg(link),
            "expires_at": timezone.localtime(issued.invitation.expires_at),
            "person": person,
            "purpose": issued.invitation.get_purpose_display(),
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
            # TODO(T8): изпращане по email
            issued = services.create_invitation(person, created_by=request.user)
        except services.LinkError as exc:
            self.message_user(request, exc.message, messages.ERROR)
            return None
        return self._link_response(request, issued, person, "accounts:invite_token")

    @admin.action(description="Линк за нова парола", permissions=["invite"])
    def create_password_reset_action(self, request, queryset):
        person = self._single_person(request, queryset)
        if person is None:
            return None
        account = OwnerAccount.objects.filter(person=person).select_related("user").first()
        if account is None:
            self.message_user(request, services.LINK_MESSAGES["no_account"], messages.ERROR)
            return None
        # TODO(T8): изпращане по email
        try:
            issued = services.create_password_reset(account, created_by=request.user)
        except services.LinkError as exc:
            self.message_user(request, exc.message, messages.ERROR)
            return None
        return self._link_response(request, issued, person, "accounts:reset_token")


@admin.register(Invitation)
class InvitationAdmin(admin.ModelAdmin):
    list_display = (
        "person",
        "purpose",
        "email",
        "created_at",
        "expires_at",
        "state_label",
        "created_by",
    )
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

    @admin.display(description="Състояние")
    def state_label(self, obj):
        return STATE_LABELS[obj.state()]

    @admin.action(description="Отмени", permissions=["revoke"])
    def revoke_action(self, request, queryset):
        revoked = sum(services.revoke(invitation, by=request.user) for invitation in queryset)
        self.message_user(request, f"Отменени линкове: {revoked}.")


@admin.register(OwnerAccount)
class OwnerAccountAdmin(admin.ModelAdmin):
    list_display = ("user", "person", "units_count")
    list_select_related = ("user", "person")
    autocomplete_fields = ("user", "person")

    @admin.display(description="Текущи обекти")
    def units_count(self, obj):
        return owned_units(obj.user).count()
