import pytest
from django.contrib import admin
from django.contrib.auth.models import Permission
from django.core import mail
from django.urls import reverse

from apps.notifications.models import OutgoingEmail

LIST = "admin:notifications_outgoingemail_changelist"


@pytest.fixture
def make_row(db):
    def make(**kwargs):
        defaults = {
            "to_email": "a@example.com",
            "subject": "Тема",
            "body": "Текст",
            "kind": "account",
        }
        return OutgoingEmail.objects.create(**{**defaults, **kwargs})

    return make


def resend(client, *rows):
    return client.post(
        reverse(LIST),
        {"action": "resend", "_selected_action": [row.pk for row in rows]},
        follow=True,
    )


def test_list_filters_and_readonly(admin_client, make_row):
    row = make_row()
    page = admin_client.get(reverse(LIST) + "?status=pending&kind=account")
    assert page.status_code == 200 and "a@example.com" in page.content.decode()
    assert admin_client.get(reverse("admin:notifications_outgoingemail_add")).status_code == 403
    change = admin_client.get(reverse("admin:notifications_outgoingemail_change", args=[row.pk]))
    assert change.status_code == 200 and "_save" not in change.content.decode()
    delete = reverse("admin:notifications_outgoingemail_delete", args=[row.pk])
    assert admin_client.post(delete, {"post": "yes"}).status_code == 403


def test_resend_action(admin_client, make_row):
    row = make_row(status="failed", attempts=5)
    response = resend(admin_client, row)
    row.refresh_from_db()
    assert row.status == "sent"
    assert "Изпратени: 1" in response.content.decode()
    assert len(mail.outbox) == 1


def test_resend_refuses_secret_rows(admin_client, make_row):
    row = make_row(status="failed", has_secret=True)
    response = resend(admin_client, row)
    assert "не се изпращат повторно" in response.content.decode()
    assert mail.outbox == []


def test_resend_permission_needs_change_outgoingemail(rf, django_user_model):
    model_admin = admin.site._registry[OutgoingEmail]
    user = django_user_model.objects.create_user("clerk", password="x", is_staff=True)
    user.user_permissions.add(Permission.objects.get(codename="view_outgoingemail"))
    request = rf.get("/")
    request.user = django_user_model.objects.get(pk=user.pk)
    assert not model_admin.has_resend_permission(request)
    user.user_permissions.add(Permission.objects.get(codename="change_outgoingemail"))
    request.user = django_user_model.objects.get(pk=user.pk)
    assert model_admin.has_resend_permission(request)
    assert not model_admin.has_change_permission(request)


def test_non_staff_403(client, django_user_model, make_row):
    user = django_user_model.objects.create_user("plain", password="x")
    client.force_login(user, backend="apps.accounts.backends.UsernameOrEmailBackend")
    assert client.get(reverse(LIST)).status_code in (302, 403)
