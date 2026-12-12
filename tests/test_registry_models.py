from datetime import date

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from apps.registry.models import Entrance, Occupancy, Person, Unit

D = date
DEFAULT_START = D(2026, 1, 1)


def occ(unit, person, role="owner", start=DEFAULT_START, end=None, **kwargs):
    return Occupancy(unit=unit, person=person, role=role, valid_from=start, valid_to=end, **kwargs)


def test_entrance_unique_per_building(building, entrance):
    with pytest.raises(IntegrityError), transaction.atomic():
        Entrance.objects.create(building=building, name="А")


def test_unit_unique_per_entrance(make_unit):
    make_unit(number="5")
    with pytest.raises(IntegrityError), transaction.atomic():
        make_unit(number="5")


def test_kind_and_role_labels_bulgarian():
    assert Unit.Kind.GARAGE.label == "Гараж"
    assert Occupancy.Role.OWNER.label == "Собственик"


def test_person_has_no_personal_id_fields():
    names = {f.name for f in Person._meta.get_fields()}
    assert names.isdisjoint({"egn", "birth_date", "address", "user"})


def test_valid_to_before_from_rejected(make_unit, make_person):
    o = occ(make_unit(), make_person(), start=D(2026, 5, 1), end=D(2026, 4, 1))
    with pytest.raises(ValidationError) as exc:
        o.clean()
    assert "valid_to" in exc.value.message_dict


def test_exempt_requires_reason(make_unit, make_person):
    o = occ(make_unit(), make_person(), fee_exempt=True, fee_exempt_reason="  ")
    with pytest.raises(ValidationError) as exc:
        o.clean()
    assert "fee_exempt_reason" in exc.value.message_dict


def test_overlap_same_person_role_unit_rejected(make_unit, make_person):
    unit, person = make_unit(), make_person()
    occ(unit, person, end=D(2026, 6, 30)).save()
    with pytest.raises(ValidationError):
        occ(unit, person, start=D(2026, 6, 1)).clean()


def test_adjacent_periods_allowed(make_unit, make_person):
    unit, person = make_unit(), make_person()
    occ(unit, person, end=D(2026, 1, 31)).save()
    occ(unit, person, start=D(2026, 2, 1)).clean()


def test_same_day_boundary_overlaps(make_unit, make_person):
    unit, person = make_unit(), make_person()
    occ(unit, person, end=D(2026, 1, 31)).save()
    with pytest.raises(ValidationError):
        occ(unit, person, start=D(2026, 1, 31)).clean()


def test_open_ended_overlap_rejected(make_unit, make_person):
    unit, person = make_unit(), make_person()
    occ(unit, person).save()
    with pytest.raises(ValidationError):
        occ(unit, person, start=D(2030, 1, 1)).clean()


def test_different_role_not_overlap(make_unit, make_person):
    unit, person = make_unit(), make_person()
    occ(unit, person).save()
    occ(unit, person, role="tenant").clean()


def test_edit_self_not_overlap(make_unit, make_person):
    o = occ(make_unit(), make_person())
    o.save()
    o.clean()


def test_active_on_boundaries(make_unit, make_person):
    unit, person = make_unit(), make_person()
    occ(unit, person, start=D(2026, 1, 1), end=D(2026, 1, 31)).save()
    active = Occupancy.objects.active_on
    assert active(D(2026, 1, 1)).count() == 1
    assert active(D(2026, 1, 31)).count() == 1
    assert active(D(2025, 12, 31)).count() == 0
    assert active(D(2026, 2, 1)).count() == 0


def test_owners_on_excludes_tenant_and_ended(make_unit, make_person):
    unit, owner, tenant, former = make_unit(), make_person(), make_person(), make_person()
    occ(unit, owner).save()
    occ(unit, tenant, role="tenant").save()
    occ(unit, former, end=D(2026, 3, 1)).save()
    assert list(unit.owners_on(D(2026, 6, 1))) == [owner]


def test_owners_on_not_fooled_by_other_rows(make_unit, make_person):
    unit, person = make_unit(), make_person()
    occ(unit, person, end=D(2026, 3, 1)).save()
    occ(unit, person, role="tenant", start=D(2026, 3, 2)).save()
    assert list(unit.owners_on(D(2026, 6, 1))) == []


def test_db_constraints_backstop(make_unit, make_person):
    with pytest.raises(IntegrityError), transaction.atomic():
        occ(make_unit(), make_person(), start=D(2026, 5, 1), end=D(2026, 4, 1)).save()
    with pytest.raises(IntegrityError), transaction.atomic():
        occ(make_unit(), make_person(), fee_exempt=True).save()
