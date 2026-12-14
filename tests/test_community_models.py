from datetime import timedelta
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.community.models import Announcement, Issue
from apps.community.validators import validate_upload_signature
from apps.expenses.models import validate_document_size
from apps.registry.models import Building, Entrance, Unit

PDF = b"%PDF-1.4 test"
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 8


def test_announcement_visible_excludes_draft_expired(make_announcement):
    now = timezone.now()
    day = timedelta(days=1)
    live = make_announcement(title="live", published_at=now - day)
    make_announcement(title="draft")
    make_announcement(title="draft with past expiry", expires_at=now - day)
    make_announcement(title="expired", published_at=now - 2 * day, expires_at=now - day)
    make_announcement(title="future", published_at=now + day)
    open_ended = make_announcement(title="open", published_at=now - day, expires_at=now + day)
    assert set(Announcement.objects.visible(now)) == {live, open_ended}
    assert Announcement.objects.get(title="draft").state(now) == "draft"
    assert Announcement.objects.get(title="draft with past expiry").state(now) == "draft"
    assert Announcement.objects.get(title="expired").state(now) == "expired"
    assert live.state(now) == "published"


def test_announcement_expiry_before_publish_invalid(make_announcement):
    now = timezone.now()
    announcement = Announcement(
        building=make_announcement().building,
        title="x",
        body="y",
        published_at=now,
        expires_at=now - timedelta(hours=1),
    )
    with pytest.raises(ValidationError) as exc:
        announcement.clean()
    assert "expires_at" in exc.value.message_dict
    with pytest.raises(IntegrityError), transaction.atomic():
        announcement.save()


def test_repair_fund_other_building_invalid(make_repair, make_fund):
    other = Building.objects.create(name="Друг блок", address="ул. Друга 2")
    repair = make_repair()
    repair.fund = make_fund(building=other)
    with pytest.raises(ValidationError) as exc:
        repair.clean()
    assert exc.value.message_dict["fund"] == ["Фондът е от друга сграда."]


def test_repair_finish_before_start_invalid(make_repair):
    repair = make_repair()
    repair.started_on = timezone.localdate()
    repair.finished_on = repair.started_on - timedelta(days=1)
    with pytest.raises(ValidationError):
        repair.clean()


def test_issue_unit_other_building_invalid(make_issue):
    other = Building.objects.create(name="Друг блок", address="ул. Друга 2")
    unit = Unit.objects.create(
        entrance=Entrance.objects.create(building=other, name="Б"),
        number="1",
        floor=1,
        kind=Unit.Kind.APARTMENT,
        area_m2=Decimal("50.00"),
        ideal_share_pct=Decimal("1.0000"),
    )
    issue = make_issue()
    issue.unit = unit
    with pytest.raises(ValidationError) as exc:
        issue.clean()
    assert "unit" in exc.value.message_dict


def test_issue_repair_other_building_invalid(make_issue, make_repair):
    other = Building.objects.create(name="Друг блок", address="ул. Друга 2")
    issue = make_issue()
    issue.repair = make_repair(building=other)
    with pytest.raises(ValidationError) as exc:
        issue.clean()
    assert "repair" in exc.value.message_dict


def field_errors(model, name, upload):
    try:
        model._meta.get_field(name).clean(upload, None)
    except ValidationError as exc:
        return exc.messages
    return []


def test_attachment_bad_extension_refused():
    upload = SimpleUploadedFile("a.exe", PDF)
    assert field_errors(Announcement, "attachment", upload)


def test_attachment_valid_pdf_accepted():
    assert field_errors(Announcement, "attachment", SimpleUploadedFile("a.pdf", PDF)) == []


def test_attachment_too_large_refused():
    upload = SimpleUploadedFile("a.pdf", PDF)
    upload.size = 10 * 1024 * 1024 + 1
    with pytest.raises(ValidationError):
        validate_document_size(upload)
    assert field_errors(Announcement, "attachment", upload)


def test_photo_pdf_refused():
    assert field_errors(Issue, "photo", SimpleUploadedFile("a.pdf", PDF))
    assert field_errors(Issue, "photo", SimpleUploadedFile("a.png", PNG)) == []


def test_signature_mismatch_refused():
    with pytest.raises(ValidationError):
        validate_upload_signature(SimpleUploadedFile("a.png", b"not a png at all"))
    with pytest.raises(ValidationError):
        validate_upload_signature(SimpleUploadedFile("a.jpg", PNG))


def test_signature_keeps_file_position():
    upload = SimpleUploadedFile("a.png", PNG)
    upload.seek(3)
    validate_upload_signature(upload)
    assert upload.tell() == 3


def test_linked_expenses_total_ignores_cancelled(make_repair, make_expense, make_fund):
    from apps.expenses.services import cancel_expense

    fund = make_fund()
    repair = make_repair(fund=fund)
    day = timezone.localdate()
    kept = make_expense(fund, Decimal("40.00"), day)
    gone = make_expense(fund, Decimal("25.00"), day)
    cancel_expense(gone, user=None, reason="грешка")
    repair.expenses.set([kept, gone])
    assert repair.linked_expenses_total == Decimal("40.00")
