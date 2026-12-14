from datetime import date, timedelta

import pytest

from apps.accounts.access import owned_buildings, owned_units
from apps.registry.models import Building, Entrance

pytestmark = pytest.mark.usefixtures("fixed_today")


@pytest.fixture
def owner(make_person, make_owner_account):
    return make_owner_account(make_person())


def test_owned_units_active_today_only(owner, make_unit, own):
    mine, other = make_unit(), make_unit()
    own(mine, owner.person)
    assert list(owned_units(owner.user)) == [mine]
    assert other not in owned_units(owner.user)


def test_valid_to_yesterday_excluded(owner, make_unit, own, fixed_today):
    own(make_unit(), owner.person, valid_to=fixed_today - timedelta(days=1))
    assert not owned_units(owner.user).exists()


def test_valid_to_today_included(owner, make_unit, own, fixed_today):
    own(make_unit(), owner.person, valid_to=fixed_today)
    assert owned_units(owner.user).count() == 1


def test_valid_from_tomorrow_excluded(owner, make_unit, own, fixed_today):
    own(make_unit(), owner.person, valid_from=fixed_today + timedelta(days=1))
    assert not owned_units(owner.user).exists()


def test_tenant_role_excluded(owner, make_unit, own):
    own(make_unit(), owner.person, role="tenant")
    assert not owned_units(owner.user).exists()


def test_owner_with_two_units_sees_both(owner, make_unit, own):
    own(make_unit(), owner.person)
    own(make_unit(), owner.person)
    assert owned_units(owner.user).count() == 2


def test_unit_with_two_owners_visible_to_both(
    owner, make_unit, own, make_person, make_owner_account
):
    second = make_owner_account(make_person())
    unit = make_unit()
    own(unit, owner.person)
    own(unit, second.person)
    assert unit in owned_units(owner.user)
    assert unit in owned_units(second.user)


def test_user_without_account_owns_nothing(db, django_user_model, make_unit, make_person, own):
    own(make_unit(), make_person())
    user = django_user_model.objects.create_user("plain", password="x")
    assert not owned_units(user).exists()
    from django.contrib.auth.models import AnonymousUser

    assert not owned_units(AnonymousUser()).exists()


def test_owned_buildings_distinct(owner, make_unit, own, building):
    own(make_unit(), owner.person)
    own(make_unit(), owner.person)
    other_building = Building.objects.create(name="Друг блок", address="ул. Друга 2")
    other_entrance = Entrance.objects.create(building=other_building, name="В")
    own(make_unit(entrance=other_entrance), owner.person, valid_from=date(2026, 1, 1))
    assert owned_buildings(owner.user).count() == 2
