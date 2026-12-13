from datetime import date
from decimal import Decimal
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.payments.models import PaymentAllocation
from apps.registry.models import Building

pytestmark = pytest.mark.usefixtures("fixed_today")

D = Decimal


@pytest.fixture
def unallocated(make_unit, make_charge, make_charge_type, make_payment):
    unit = make_unit()
    make_payment(unit, D("30.00"), date(2026, 1, 5))
    make_charge(unit, (2026, 1), make_charge_type(), D("10.00"), date(2026, 1, 10))
    return unit


@pytest.mark.parametrize("with_building", [False, True])
def test_allocate_payments_command(building, unallocated, with_building):
    args = ["--building", str(building.pk)] if with_building else []
    out = StringIO()
    call_command("allocate_payments", *args, stdout=out)
    assert PaymentAllocation.objects.get().amount == D("10.00")
    assert "Нови разпределения: 1, увеличени: 0, аванс общо: 20.00" in out.getvalue()
    again = StringIO()
    call_command("allocate_payments", *args, stdout=again)
    assert "Нови разпределения: 0, увеличени: 0, аванс общо: 20.00" in again.getvalue()
    assert PaymentAllocation.objects.count() == 1


def test_allocate_payments_missing_building(db):
    missing = Building.objects.count() + 1000
    with pytest.raises(CommandError, match="Няма сграда"):
        call_command("allocate_payments", "--building", str(missing))
