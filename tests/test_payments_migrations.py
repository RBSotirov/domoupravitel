import importlib
from datetime import date
from decimal import Decimal

import pytest
from django.apps import apps

from apps.payments.models import PaymentAllocation

pytestmark = pytest.mark.usefixtures("fixed_today")

D = Decimal


def test_backfill_allocated_on(make_unit, make_charge, make_charge_type, make_payment):
    unit = make_unit()
    ct = make_charge_type()
    make_charge(unit, (2026, 1), ct, D("10.00"), date(2026, 1, 10))
    make_charge(unit, (2026, 3), ct, D("10.00"), date(2026, 3, 10))
    make_payment(unit, D("20.00"), date(2026, 1, 20))
    expected = dict(PaymentAllocation.objects.values_list("pk", "allocated_on"))
    PaymentAllocation.objects.update(allocated_on=date(2000, 1, 1))

    module = importlib.import_module("apps.payments.migrations.0002_paymentallocation_allocated_on")
    module.backfill_allocated_on(apps, None)

    assert dict(PaymentAllocation.objects.values_list("pk", "allocated_on")) == expected
    assert set(expected.values()) == {date(2026, 1, 20), date(2026, 3, 1)}
