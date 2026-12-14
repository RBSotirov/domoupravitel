import logging
from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.community import services
from apps.community.models import (
    Announcement,
    Issue,
    IssueStatusChange,
    Repair,
    RepairStatusChange,
)

pytestmark = pytest.mark.usefixtures("fixed_today")


@pytest.fixture
def staff(django_user_model):
    return django_user_model.objects.create_user("staff", password="x", is_staff=True)


@pytest.fixture
def owner(make_person, make_owner_account, make_unit, own):
    unit = make_unit()
    person = make_person()
    own(unit, person)
    return make_owner_account(person).user, unit


def test_repair_status_change_recorded_each_change(make_fund, building, staff):
    repair = Repair(
        building=building,
        title="Покрив",
        estimated_cost=Decimal("10.00"),
        fund=make_fund(),
    )
    services.save_repair(repair, user=staff, created=True)
    repair.status = Repair.Status.APPROVED
    services.save_repair(repair, user=staff, note="одобрено", created=False)
    repair.status = Repair.Status.DONE
    services.save_repair(repair, user=staff, created=False)
    rows = list(RepairStatusChange.objects.filter(repair=repair))
    assert [(r.from_status, r.to_status) for r in rows] == [
        ("", "proposed"),
        ("proposed", "approved"),
        ("approved", "done"),
    ]
    assert rows[1].note == "одобрено" and rows[1].changed_by == staff


def test_no_history_row_without_status_change(make_repair, staff):
    repair = make_repair()
    services.save_repair(repair, user=staff, created=True)
    repair.title = "Ново заглавие"
    services.save_repair(repair, user=staff, created=False)
    assert RepairStatusChange.objects.filter(repair=repair).count() == 1


def test_save_repair_reads_old_status_from_db(make_repair, staff):
    repair = make_repair(status=Repair.Status.APPROVED)
    stale = Repair.objects.get(pk=repair.pk)
    Repair.objects.filter(pk=repair.pk).update(status=Repair.Status.IN_PROGRESS)
    stale.status = Repair.Status.DONE
    services.save_repair(stale, user=staff, created=False)
    change = RepairStatusChange.objects.get(repair=repair)
    assert (change.from_status, change.to_status) == ("in_progress", "done")


def test_save_repair_fund_other_building_refused(make_repair, make_fund, staff):
    from apps.registry.models import Building

    other = Building.objects.create(name="Друг блок", address="ул. Друга 2")
    repair = make_repair()
    repair.fund = make_fund(building=other)
    with pytest.raises(services.CommunityError):
        services.save_repair(repair, user=staff, created=False)


def test_save_repair_keeps_allocation(make_repair, make_charge_type, staff):
    repair = make_repair()
    stale = Repair.objects.get(pk=repair.pk)
    charge_type = make_charge_type(fund=repair.fund)
    Repair.objects.filter(pk=repair.pk).update(charge_type=charge_type)
    services.save_repair(stale, user=staff, created=False)
    repair.refresh_from_db()
    assert repair.charge_type_id == charge_type.pk


def test_issue_status_history(make_issue, staff):
    issue = make_issue()
    issue.status = Issue.Status.RESOLVED
    assert services.save_issue_status(issue, user=staff, note="готово") == ("new", "resolved")
    assert services.save_issue_status(issue, user=staff) is None
    rows = IssueStatusChange.objects.filter(issue=issue)
    assert rows.count() == 1 and rows.get().note == "готово"


def test_issue_status_change_notifies_on_commit(
    make_issue, staff, django_capture_on_commit_callbacks, caplog
):
    issue = make_issue()
    issue.status = Issue.Status.IN_PROGRESS
    with caplog.at_level(logging.INFO, logger="apps.community.notifications"):
        with django_capture_on_commit_callbacks(execute=False) as callbacks:
            services.save_issue_status(issue, user=staff)
        assert "issue_status_changed" not in caplog.text
        for callback in callbacks:
            callback()
    assert f"issue_status_changed id={issue.pk}" in caplog.text
    assert "new->in_progress" in caplog.text


def test_notifications_log_ids_only(
    make_issue, make_announcement, staff, django_capture_on_commit_callbacks, caplog
):
    issue = make_issue(title="Секретно заглавие", description="Таен текст", location="Таен етаж")
    announcement = make_announcement(title="Секретна обява", body="Таен текст на обява")
    issue.status = Issue.Status.RESOLVED
    with caplog.at_level(logging.INFO, logger="apps.community.notifications"):
        with django_capture_on_commit_callbacks(execute=True):
            services.save_issue_status(issue, user=staff)
            services.publish_announcements(
                Announcement.objects.filter(pk=announcement.pk), now=timezone.now()
            )
    assert "announcement_published" in caplog.text and "issue_status_changed" in caplog.text
    for secret in ("Секретно", "Секретна", "Таен", "staff"):
        assert secret not in caplog.text


def test_submit_issue_foreign_unit_refused(owner, make_unit, make_person, own, building):
    user, _ = owner
    foreign = make_unit()
    own(foreign, make_person())
    with pytest.raises(services.CommunityError):
        services.submit_issue(
            user=user,
            unit=foreign,
            building=building,
            location="x",
            title="t",
            description="d",
            photo=None,
        )
    assert not Issue.objects.exists()


def test_submit_issue_records_history_and_derives_building(owner):
    user, unit = owner
    issue = services.submit_issue(
        user=user,
        unit=unit,
        building=None,
        location="кухня",
        title="t",
        description="d",
        photo=None,
    )
    assert issue.building == unit.entrance.building and issue.submitted_by == user
    assert issue.status == Issue.Status.NEW
    change = IssueStatusChange.objects.get(issue=issue)
    assert (change.from_status, change.to_status) == ("", "new")


def test_submit_issue_common_part_building_choice(owner, building):
    user, _ = owner
    issue = services.submit_issue(
        user=user,
        unit=None,
        building=building,
        location="асансьор",
        title="t",
        description="d",
        photo=None,
    )
    assert issue.unit is None and issue.building == building


def test_submit_issue_common_part_foreign_building_refused(owner):
    from apps.registry.models import Building

    user, _ = owner
    other = Building.objects.create(name="Друг блок", address="ул. Друга 2")
    with pytest.raises(services.CommunityError):
        services.submit_issue(
            user=user,
            unit=None,
            building=other,
            location="x",
            title="t",
            description="d",
            photo=None,
        )


def test_link_issue_to_repair_twice_refused(make_issue, make_repair):
    issue, repair = make_issue(), make_repair()
    services.link_issue_to_repair(issue.pk, repair)
    issue.refresh_from_db()
    assert issue.repair == repair
    with pytest.raises(services.CommunityError):
        services.link_issue_to_repair(issue.pk, repair)


def test_link_issue_to_repair_other_building_refused(make_issue, make_repair):
    from apps.registry.models import Building

    other = Building.objects.create(name="Друг блок", address="ул. Друга 2")
    with pytest.raises(services.CommunityError):
        services.link_issue_to_repair(make_issue().pk, make_repair(building=other))


def test_publish_announcements_skips_published(make_announcement):
    now = timezone.now()
    first = make_announcement(title="a")
    already = make_announcement(title="b", published_at=now - timedelta(days=1))
    queryset = Announcement.objects.all()
    assert services.publish_announcements(queryset, now=now) == (1, 0)
    first.refresh_from_db()
    already.refresh_from_db()
    assert first.published_at == now
    assert already.published_at == now - timedelta(days=1)


def test_publish_skips_expired_draft(make_announcement):
    now = timezone.now()
    expired = make_announcement(expires_at=now - timedelta(days=1))
    assert services.publish_announcements(Announcement.objects.all(), now=now) == (0, 1)
    expired.refresh_from_db()
    assert expired.published_at is None


def test_check_repair_expenses_refuses_other_fund_and_cancelled(
    make_repair, make_expense, make_fund
):
    from apps.expenses.services import cancel_expense

    repair = make_repair()
    day = timezone.localdate()
    good = make_expense(repair.fund, Decimal("5.00"), day)
    other = make_expense(make_fund(), Decimal("5.00"), day)
    repair.expenses.set([good])
    services.check_repair_expenses(repair)
    repair.expenses.set([good, other])
    with pytest.raises(services.CommunityError):
        services.check_repair_expenses(repair)
    cancel_expense(good, user=None, reason="грешка")
    repair.expenses.set([good])
    with pytest.raises(services.CommunityError, match="анулиран"):
        services.check_repair_expenses(repair)
