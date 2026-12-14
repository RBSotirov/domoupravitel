import logging
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import Permission
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.community.forms import RepairAdminForm
from apps.community.models import (
    Announcement,
    Issue,
    IssueStatusChange,
    Repair,
    RepairStatusChange,
)
from apps.registry.models import Building

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 8
PDF = b"%PDF-1.4 test"
INLINE_MGMT = {
    "status_changes-TOTAL_FORMS": "0",
    "status_changes-INITIAL_FORMS": "0",
    "status_changes-MIN_NUM_FORMS": "0",
    "status_changes-MAX_NUM_FORMS": "1000",
}


def repair_post(repair, **overrides):
    data = {
        "building": repair.building_id,
        "title": repair.title,
        "description": "",
        "status": repair.status,
        "estimated_cost": "100.00",
        "actual_cost": "",
        "fund": repair.fund_id,
        "contractor": "",
        "decision_date": "",
        "decision_note": "",
        "started_on": "",
        "finished_on": "",
        "is_public": "on",
        "status_note": "",
        "source_issue": "",
        **INLINE_MGMT,
    }
    return {**data, **overrides}


def test_publish_action_sets_published_at_and_notifies(
    admin_client, make_announcement, django_capture_on_commit_callbacks, caplog
):
    draft = make_announcement()
    url = reverse("admin:community_announcement_changelist")
    with caplog.at_level(logging.INFO, logger="apps.community.notifications"):
        with django_capture_on_commit_callbacks(execute=True):
            response = admin_client.post(
                url, {"action": "publish", "_selected_action": [draft.pk]}, follow=True
            )
    draft.refresh_from_db()
    assert draft.published_at is not None
    assert "Публикувани: 1." in response.content.decode()
    assert f"announcement_published id={draft.pk}" in caplog.text


def test_publish_action_warns_about_expired(admin_client, make_announcement):
    expired = make_announcement(expires_at=timezone.now() - timedelta(days=1))
    url = reverse("admin:community_announcement_changelist")
    response = admin_client.post(
        url, {"action": "publish", "_selected_action": [expired.pk]}, follow=True
    )
    assert "Пропуснати (вече изтекли): 1." in response.content.decode()


def test_announcement_state_filter(admin_client, make_announcement):
    now = timezone.now()
    day = timedelta(days=1)
    draft = make_announcement(title="d")
    live = make_announcement(title="l", published_at=now - day)
    gone = make_announcement(title="g", published_at=now - 2 * day, expires_at=now - day)
    url = reverse("admin:community_announcement_changelist")

    def listed(state):
        response = admin_client.get(url, {"state": state})
        return set(response.context["cl"].queryset)

    assert listed("draft") == {draft}
    assert listed("published") == {live}
    assert listed("expired") == {gone}


def test_future_published_at_refused(admin_client, building):
    future = timezone.localtime(timezone.now() + timedelta(days=2))
    response = admin_client.post(
        reverse("admin:community_announcement_add"),
        {
            "building": building.pk,
            "title": "Скоро",
            "body": "текст",
            "published_at_0": f"{future:%Y-%m-%d}",
            "published_at_1": f"{future:%H:%M:%S}",
            "expires_at_0": "",
            "expires_at_1": "",
        },
    )
    assert response.status_code == 200
    assert "Насрочено публикуване не се поддържа" in response.content.decode()
    assert not Announcement.objects.exists()


def test_repair_admin_status_change_with_note(admin_client, make_repair, admin_user):
    repair = make_repair()
    url = reverse("admin:community_repair_change", args=[repair.pk])
    data = repair_post(repair, status="approved", status_note="Одобрено на събрание")
    response = admin_client.post(url, data)
    assert response.status_code == 302
    repair.refresh_from_db()
    assert repair.status == "approved"
    change = RepairStatusChange.objects.get(repair=repair)
    assert (change.from_status, change.to_status) == ("proposed", "approved")
    assert change.note == "Одобрено на събрание" and change.changed_by == admin_user


def test_repair_admin_add_records_creation_and_owner(admin_client, building, make_fund, admin_user):
    fund = make_fund()
    data = repair_post(Repair(building=building, fund=fund, title="Нов", status="proposed"))
    response = admin_client.post(reverse("admin:community_repair_add"), data)
    assert response.status_code == 302
    repair = Repair.objects.get()
    assert repair.created_by == admin_user
    assert RepairStatusChange.objects.get(repair=repair).from_status == ""


def test_link_expense_other_building_refused(admin_client, make_repair, make_fund, make_expense):
    other = Building.objects.create(name="Друг блок", address="ул. Друга 2")
    foreign = make_expense(make_fund(building=other), Decimal("5.00"), timezone.localdate())
    repair = make_repair()
    data = repair_post(repair, title="Нов", expenses=[foreign.pk])
    response = admin_client.post(reverse("admin:community_repair_add"), data)
    assert response.status_code == 200
    assert f"Разход №{foreign.pk} е от друга сграда или друг фонд." in response.content.decode()
    assert Repair.objects.count() == 1


def test_link_expense_other_fund_refused(admin_client, make_repair, make_fund, make_expense):
    repair = make_repair()
    foreign = make_expense(make_fund(), Decimal("5.00"), timezone.localdate())
    url = reverse("admin:community_repair_change", args=[repair.pk])
    response = admin_client.post(url, repair_post(repair, expenses=[foreign.pk]))
    assert response.status_code == 200
    assert response.context["adminform"].form.errors.get("expenses")
    assert repair.expenses.count() == 0


def test_link_expense_same_fund_accepted(admin_client, make_repair, make_expense):
    repair = make_repair()
    expense = make_expense(repair.fund, Decimal("5.00"), timezone.localdate())
    url = reverse("admin:community_repair_change", args=[repair.pk])
    response = admin_client.post(url, repair_post(repair, expenses=[expense.pk]))
    assert response.status_code == 302
    assert list(repair.expenses.all()) == [expense]


def test_link_expense_refusal_rolls_back(
    admin_client, make_repair, make_fund, make_expense, building, monkeypatch
):
    # The form check is bypassed so that the service check under lock is what refuses.
    monkeypatch.setattr(RepairAdminForm, "clean", lambda self: self.cleaned_data)
    fund = make_fund()
    foreign = make_expense(make_fund(), Decimal("5.00"), timezone.localdate())
    data = repair_post(Repair(building=building, fund=fund, title="Нов"), expenses=[foreign.pk])
    response = admin_client.post(reverse("admin:community_repair_add"), data)
    assert response.status_code == 302
    assert not Repair.objects.exists()
    assert not RepairStatusChange.objects.exists()


def test_linked_total_vs_estimate(admin_client, make_repair, make_expense):
    repair = make_repair(estimated_cost=Decimal("100.00"))
    repair.expenses.add(make_expense(repair.fund, Decimal("40.00"), timezone.localdate()))
    response = admin_client.get(reverse("admin:community_repair_change", args=[repair.pk]))
    assert "Свързани разходи 40.00 € от прогнозни 100.00 € (остават 60.00 €)" in (
        response.content.decode()
    )


def test_issue_changelist_new_first(admin_client, make_issue):
    call_command("check")
    resolved = make_issue(title="r", status=Issue.Status.RESOLVED)
    new_old = make_issue(title="n1")
    new_late = make_issue(title="n2")
    later_resolved = make_issue(title="r2", status=Issue.Status.REJECTED)
    response = admin_client.get(reverse("admin:community_issue_changelist"))
    assert list(response.context["cl"].result_list) == [new_late, new_old, later_resolved, resolved]


def issue_post(issue, **overrides):
    data = {
        "status": issue.status,
        "status_note": "",
        "public_reply": "",
        "staff_note": "",
        "repair": "",
        **INLINE_MGMT,
    }
    return {**data, **overrides}


def test_issue_admin_status_and_public_reply(admin_client, make_issue, admin_user):
    issue = make_issue()
    url = reverse("admin:community_issue_change", args=[issue.pk])
    data = issue_post(
        issue, status="resolved", public_reply="Оправено.", staff_note="вътрешно", status_note="ok"
    )
    assert admin_client.post(url, data).status_code == 302
    issue.refresh_from_db()
    assert issue.status == "resolved"
    assert (issue.public_reply, issue.staff_note) == ("Оправено.", "вътрешно")
    change = IssueStatusChange.objects.get(issue=issue)
    assert (change.from_status, change.to_status) == ("new", "resolved")
    assert change.changed_by == admin_user


def test_issue_admin_repair_from_other_building_refused(admin_client, make_issue, make_repair):
    other = Building.objects.create(name="Друг блок", address="ул. Друга 2")
    issue = make_issue()
    foreign = make_repair(building=other)
    url = reverse("admin:community_issue_change", args=[issue.pk])
    response = admin_client.post(url, issue_post(issue, repair=foreign.pk))
    assert response.status_code == 200
    issue.refresh_from_db()
    assert issue.repair is None


def test_issue_admin_has_no_add(admin_client):
    assert admin_client.get(reverse("admin:community_issue_add")).status_code == 403


def test_create_repair_from_issue_prefills_and_links(admin_client, make_issue, make_fund, building):
    issue = make_issue(title="Течe покривът", description="Капе в таванa", location="таван")
    changelist = reverse("admin:community_issue_changelist")
    response = admin_client.post(
        changelist, {"action": "create_repair", "_selected_action": [issue.pk]}
    )
    add_url = reverse("admin:community_repair_add")
    assert response.status_code == 302 and response.url == f"{add_url}?from_issue={issue.pk}"
    page = admin_client.get(add_url, {"from_issue": issue.pk})
    initial = page.context["adminform"].form.initial
    assert initial["building"] == building.pk and initial["title"] == "Течe покривът"
    assert "Място: таван" in initial["description"] and initial["source_issue"] == issue.pk
    assert "Проверете описанието за лични данни" in page.content.decode()
    data = repair_post(
        Repair(building=building, fund=make_fund(), title="Покрив"),
        source_issue=issue.pk,
        description=initial["description"],
    )
    assert admin_client.post(add_url, data).status_code == 302
    issue.refresh_from_db()
    assert issue.repair == Repair.objects.get()


def test_create_repair_action_needs_single_issue_without_repair(
    admin_client, make_issue, make_repair
):
    linked = make_issue(repair=make_repair())
    changelist = reverse("admin:community_issue_changelist")
    response = admin_client.post(
        changelist, {"action": "create_repair", "_selected_action": [linked.pk]}, follow=True
    )
    assert "Изберете точно един сигнал без ремонт." in response.content.decode()


def test_admin_attachment_view_requires_staff(
    admin_client, client, make_announcement, settings, tmp_path, otp_login, django_user_model
):
    settings.MEDIA_ROOT = tmp_path
    announcement = make_announcement(attachment=SimpleUploadedFile("a.pdf", PDF))
    url = reverse("admin:community_announcement_attachment", args=[announcement.pk])
    response = admin_client.get(url)
    assert response.status_code == 200
    assert response["Content-Type"] == "application/pdf"
    assert response["X-Content-Type-Options"] == "nosniff"
    assert "attachment" in response["Content-Disposition"]
    assert client.get(url).status_code == 302
    nobody = django_user_model.objects.create_user("nobody", password="x", is_staff=True)
    other = Client()
    otp_login(other, nobody)
    assert other.get(url).status_code == 403


def test_admin_photo_view_serves_image_inline(admin_client, make_issue, settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    issue = make_issue(photo=SimpleUploadedFile("p.png", PNG))
    response = admin_client.get(reverse("admin:community_issue_photo", args=[issue.pk]))
    assert response["Content-Type"] == "image/png"
    assert "attachment" not in response["Content-Disposition"]


def test_admin_no_media_url_on_issue_change_page(admin_client, make_issue, settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    issue = make_issue(photo=SimpleUploadedFile("p.png", PNG))
    content = admin_client.get(
        reverse("admin:community_issue_change", args=[issue.pk])
    ).content.decode()
    assert "/media/" not in content
    assert reverse("admin:community_issue_photo", args=[issue.pk]) in content


def test_admin_no_media_url_on_announcement_change_page(
    admin_client, make_announcement, settings, tmp_path
):
    settings.MEDIA_ROOT = tmp_path
    announcement = make_announcement(attachment=SimpleUploadedFile("a.pdf", PDF))
    content = admin_client.get(
        reverse("admin:community_announcement_change", args=[announcement.pk])
    ).content.decode()
    assert "/media/" not in content


def test_allocate_view_permissions(make_repair, otp_login, django_user_model):
    repair = make_repair(status="approved")
    user = django_user_model.objects.create_user("limited", password="x", is_staff=True)
    user.user_permissions.add(Permission.objects.get(codename="change_repair"))
    client = Client()
    otp_login(client, user)
    url = reverse("admin:community_repair_allocate", args=[repair.pk])
    assert client.get(url).status_code == 403


def test_repair_with_charge_type_cannot_be_deleted(admin_client, make_repair, make_charge_type):
    repair = make_repair()
    repair.charge_type = make_charge_type(fund=repair.fund)
    repair.save()
    url = reverse("admin:community_repair_delete", args=[repair.pk])
    assert admin_client.get(url).status_code == 403


def test_announcement_view_only_page_has_no_media_url(
    make_announcement, settings, tmp_path, otp_login, django_user_model
):
    settings.MEDIA_ROOT = tmp_path
    announcement = make_announcement(attachment=SimpleUploadedFile("a.pdf", PDF))
    user = django_user_model.objects.create_user("viewer", password="x", is_staff=True)
    user.user_permissions.add(Permission.objects.get(codename="view_announcement"))
    client = Client()
    otp_login(client, user)
    content = client.get(
        reverse("admin:community_announcement_change", args=[announcement.pk])
    ).content.decode()
    assert "/media/" not in content
    assert reverse("admin:community_announcement_attachment", args=[announcement.pk]) in content
