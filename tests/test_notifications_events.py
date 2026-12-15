import logging
from datetime import timedelta

import pytest
from django.core import mail
from django.urls import reverse
from django.utils import timezone

from apps.community import notifications
from apps.community.models import Issue
from apps.notifications.models import OutgoingEmail
from apps.registry.models import Building, Entrance, Unit

pytestmark = pytest.mark.usefixtures("fixed_today")


@pytest.fixture
def owner(make_person, make_owner_account, make_unit, own):
    person = make_person(full_name="Петър Собственик", email="petar@example.com")
    own(make_unit(), person)
    return make_owner_account(person, username="petar")


@pytest.fixture
def published(make_announcement):
    return make_announcement(
        title="Спиране на водата",
        body="Водата ще бъде спряна във вторник.",
        published_at=timezone.now() - timedelta(minutes=1),
    )


def publish(announcement, capture):
    with capture(execute=True):
        return notifications.announcement_published(announcement)


def recipients():
    return sorted(address for message in mail.outbox for address in message.to)


def test_announcement_only_building_owners(owner, published, django_capture_on_commit_callbacks):
    assert publish(published, django_capture_on_commit_callbacks) == 1
    assert recipients() == ["petar@example.com"]
    body = mail.outbox[0].body
    assert "Спиране на водата" in body and "Водата ще бъде спряна" in body
    assert f"https://app.example.com/my/announcements/{published.pk}/" in body


def test_announcement_other_building_owner_gets_nothing(
    owner, published, make_person, make_owner_account, own, django_capture_on_commit_callbacks
):
    other = Building.objects.create(name="Друг блок", address="ул. Друга 2")
    unit = Unit.objects.create(
        entrance=Entrance.objects.create(building=other, name="Б"),
        number="1",
        floor=1,
        kind="apartment",
        area_m2="40.00",
        ideal_share_pct="1.0000",
    )
    stranger = make_person(email="stranger@example.com")
    own(unit, stranger)
    make_owner_account(stranger)
    publish(published, django_capture_on_commit_callbacks)
    assert recipients() == ["petar@example.com"]


def test_inactive_or_no_email_or_tenant_gets_nothing(
    published, make_person, make_owner_account, make_unit, own, django_capture_on_commit_callbacks
):
    unit = make_unit()
    inactive = make_owner_account(make_person())
    own(unit, inactive.person)
    inactive.user.is_active = False
    inactive.user.save()
    no_email = make_owner_account(make_person())
    own(unit, no_email.person)
    no_email.user.email = ""
    no_email.user.save()
    tenant = make_owner_account(make_person())
    own(unit, tenant.person, role="tenant")
    staff = make_owner_account(make_person())
    own(unit, staff.person)
    staff.user.is_staff = True
    staff.user.save()
    publish(published, django_capture_on_commit_callbacks)
    assert mail.outbox == []


def test_pref_off_no_announcement_email(owner, published, django_capture_on_commit_callbacks):
    owner.email_announcements = False
    owner.save()
    publish(published, django_capture_on_commit_callbacks)
    assert mail.outbox == []


def test_announcement_no_attachment_link(
    owner, make_announcement, django_capture_on_commit_callbacks
):
    announcement = make_announcement(
        published_at=timezone.now() - timedelta(minutes=1), attachment="x/plan.pdf"
    )
    publish(announcement, django_capture_on_commit_callbacks)
    assert "attachment" not in mail.outbox[0].body and "plan.pdf" not in mail.outbox[0].body


def test_announcement_not_sent_twice(owner, published, django_capture_on_commit_callbacks):
    publish(published, django_capture_on_commit_callbacks)
    assert publish(published, django_capture_on_commit_callbacks) == 0
    assert len(mail.outbox) == 1


def test_draft_announcement_sends_nothing(
    owner, make_announcement, django_capture_on_commit_callbacks
):
    assert publish(make_announcement(), django_capture_on_commit_callbacks) == 0


def test_announcement_without_public_url_warns_and_sends_nothing(
    owner, published, settings, django_capture_on_commit_callbacks, admin_client, make_announcement
):
    settings.PUBLIC_URL = ""
    assert publish(published, django_capture_on_commit_callbacks) == 0
    draft = make_announcement()
    url = reverse("admin:community_announcement_changelist")
    with django_capture_on_commit_callbacks(execute=True):
        response = admin_client.post(
            url, {"action": "publish", "_selected_action": [draft.pk]}, follow=True
        )
    assert "Писмата не са изпратени: липсва DJANGO_PUBLIC_URL." in response.content.decode()
    assert mail.outbox == []


def test_announcement_publish_action_sends(
    owner, make_announcement, admin_client, django_capture_on_commit_callbacks
):
    draft = make_announcement()
    url = reverse("admin:community_announcement_changelist")
    with django_capture_on_commit_callbacks(execute=True):
        admin_client.post(url, {"action": "publish", "_selected_action": [draft.pk]})
    assert recipients() == ["petar@example.com"]


def test_smtp_error_marks_failed_request_ok(
    owner, make_announcement, admin_client, settings, django_capture_on_commit_callbacks
):
    settings.EMAIL_BACKEND = "tests.email_backends.FailingBackend"
    draft = make_announcement()
    url = reverse("admin:community_announcement_changelist")
    with django_capture_on_commit_callbacks(execute=True):
        response = admin_client.post(
            url, {"action": "publish", "_selected_action": [draft.pk]}, follow=True
        )
    assert response.status_code == 200
    assert OutgoingEmail.objects.get().status == "failed"


@pytest.fixture
def issue(make_issue, owner):
    return make_issue(
        title="Тече покривът",
        submitted_by=owner.user,
        status=Issue.Status.IN_PROGRESS,
        public_reply="Майстор идва в сряда.",
        staff_note="ВЪТРЕШНО-СЕКРЕТНО",
    )


def test_issue_email_has_reply_not_staff_note(issue, owner, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        notifications.issue_status_changed(issue, "new", "in_progress")
    sent = mail.outbox[0]
    assert sent.to == ["petar@example.com"]
    text = sent.subject + sent.body
    assert "в работа" in text and "Майстор идва в сряда." in text
    assert "ВЪТРЕШНО-СЕКРЕТНО" not in text


def test_issue_email_only_to_submitter(
    issue,
    owner,
    make_person,
    make_owner_account,
    own,
    make_unit,
    django_capture_on_commit_callbacks,
):
    other = make_person(email="other@example.com")
    own(make_unit(), other)
    make_owner_account(other)
    with django_capture_on_commit_callbacks(execute=True):
        notifications.issue_status_changed(issue, "new", "in_progress")
    assert recipients() == ["petar@example.com"]


def test_issue_pref_off_no_email(issue, owner, django_capture_on_commit_callbacks):
    owner.email_issues = False
    owner.save()
    with django_capture_on_commit_callbacks(execute=True):
        assert notifications.issue_status_changed(issue, "new", "in_progress") == 0
    assert mail.outbox == []


def test_preference_emails_have_profile_link_and_single_recipient(
    owner, published, issue, django_capture_on_commit_callbacks
):
    publish(published, django_capture_on_commit_callbacks)
    with django_capture_on_commit_callbacks(execute=True):
        notifications.issue_status_changed(issue, "new", "in_progress")
    assert len(mail.outbox) == 2
    for message in mail.outbox:
        assert "https://app.example.com/accounts/profile/#notifications" in message.body
        assert len(message.to) == 1 and message.cc == [] and message.bcc == []


def test_emails_have_no_foreign_names(
    owner,
    published,
    make_person,
    make_owner_account,
    own,
    make_unit,
    django_capture_on_commit_callbacks,
):
    other = make_person(full_name="Чужд Собственик", email="other@example.com")
    own(make_unit(), other)
    make_owner_account(other)
    publish(published, django_capture_on_commit_callbacks)
    assert all("Чужд Собственик" not in m.body + m.subject for m in mail.outbox)
    assert all("Петър Собственик" not in m.body + m.subject for m in mail.outbox)


def test_logs_have_no_addresses(owner, published, caplog, django_capture_on_commit_callbacks):
    with caplog.at_level(logging.DEBUG):
        publish(published, django_capture_on_commit_callbacks)
    assert "@example.com" not in caplog.text
