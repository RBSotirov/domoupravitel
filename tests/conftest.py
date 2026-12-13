import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

SETTINGS_PATH = Path(__file__).resolve().parent.parent / "domoupravitel" / "settings.py"

SETTINGS_ENV_VARS = (
    "DJANGO_SECRET_KEY",
    "DJANGO_DEBUG",
    "DJANGO_ALLOWED_HOSTS",
    "DJANGO_CSRF_TRUSTED_ORIGINS",
    "DJANGO_SECURE_SSL_REDIRECT",
    "DJANGO_SECURE_HSTS_SECONDS",
    "DJANGO_SECURE_HSTS_INCLUDE_SUBDOMAINS",
    "DJANGO_SECURE_HSTS_PRELOAD",
    "DJANGO_MEDIA_ROOT",
    "DJANGO_CONN_MAX_AGE",
    "POSTGRES_DB",
    "POSTGRES_USER",
    "POSTGRES_PASSWORD",
    "POSTGRES_HOST",
    "POSTGRES_PORT",
)


@pytest.fixture
def load_settings(monkeypatch):
    def load(env: dict[str, str]) -> ModuleType:
        for name in SETTINGS_ENV_VARS:
            monkeypatch.delenv(name, raising=False)
        for name, value in env.items():
            monkeypatch.setenv(name, value)
        spec = importlib.util.spec_from_file_location("_settings_under_test", SETTINGS_PATH)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    return load


@pytest.fixture
def building(db):
    from apps.registry.models import Building

    return Building.objects.create(name="Тестов блок", address="ул. Примерна 1, Тестов град")


@pytest.fixture
def entrance(building):
    from apps.registry.models import Entrance

    return Entrance.objects.create(building=building, name="А")


@pytest.fixture
def make_unit(entrance):
    from decimal import Decimal

    from apps.registry.models import Unit

    counter = iter(range(1, 10_000))

    def make(share="1.0000", **kwargs):
        defaults = {
            "entrance": entrance,
            "number": str(next(counter)),
            "floor": 1,
            "kind": Unit.Kind.APARTMENT,
            "area_m2": Decimal("50.00"),
            "ideal_share_pct": Decimal(share),
        }
        return Unit.objects.create(**{**defaults, **kwargs})

    return make


@pytest.fixture
def make_person(db):
    from apps.registry.models import Person

    counter = iter(range(1, 10_000))

    def make(**kwargs):
        n = next(counter)
        defaults = {"full_name": f"Иван Тестов {n}", "email": f"test{n}@example.com"}
        return Person.objects.create(**{**defaults, **kwargs})

    return make


@pytest.fixture
def make_fund(building):
    from apps.billing.models import Fund

    counter = iter(range(1, 10_000))

    def make(**kwargs):
        defaults = {"building": building, "name": f"Фонд {next(counter)}"}
        return Fund.objects.create(**{**defaults, **kwargs})

    return make


@pytest.fixture
def make_charge_type(building, make_fund):
    from datetime import date
    from decimal import Decimal

    from apps.billing.models import ChargeType

    counter = iter(range(1, 10_000))

    def make(units=(), excluded_units=(), **kwargs):
        defaults = {
            "building": building,
            "name": f"Вид {next(counter)}",
            "frequency": "monthly",
            "amount_mode": "rate",
            "method": "per_unit",
            "amount": Decimal("10.00"),
            "scope": "all",
            "valid_from": date(2027, 1, 1),
            "due_day": 10,
        }
        defaults = {**defaults, **kwargs}
        if "fund" not in defaults:
            defaults["fund"] = make_fund(building=defaults["building"])
        charge_type = ChargeType.objects.create(**defaults)
        if units:
            charge_type.units.set(units)
        if excluded_units:
            charge_type.excluded_units.set(excluded_units)
        return charge_type

    return make


@pytest.fixture
def fixed_today(monkeypatch):
    from datetime import date

    from django.utils import timezone

    today = date(2027, 6, 30)
    monkeypatch.setattr(timezone, "localdate", lambda *args, **kwargs: today)
    return today


@pytest.fixture
def make_charge():
    from apps.billing.models import Charge, Period

    def make(unit, period, charge_type, amount, due_date):
        year, month = period
        stored, _ = Period.objects.get_or_create(year=year, month=month)
        return Charge.objects.create(
            unit=unit,
            period=stored,
            charge_type=charge_type,
            amount=amount,
            due_date=due_date,
            basis="тест",
        )

    return make


@pytest.fixture
def make_payment(db):
    def make(unit, amount, paid_on, method="bank", **kwargs):
        from apps.payments.models import Payment
        from apps.payments.services import record_payment

        payment = Payment(unit=unit, amount=amount, paid_on=paid_on, method=method, **kwargs)
        return record_payment(payment, user=None)

    return make


@pytest.fixture
def set_now(monkeypatch):
    """Freeze ``timezone.now`` (``fixed_today`` only patches ``localdate``)."""

    def setter(moment=None):
        from datetime import datetime
        from zoneinfo import ZoneInfo

        from django.utils import timezone

        moment = moment or datetime(2027, 6, 30, 12, 0)
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=ZoneInfo("Europe/Sofia"))
        monkeypatch.setattr(timezone, "now", lambda: moment)
        return moment

    return setter


@pytest.fixture
def make_category(db):
    from apps.expenses.models import ExpenseCategory

    counter = iter(range(1, 10_000))

    def make(name=None, **kwargs):
        return ExpenseCategory.objects.create(name=name or f"Категория {next(counter)}", **kwargs)

    return make


@pytest.fixture
def make_expense(make_category):
    def make(fund, amount, spent_on, category=None, user=None, **kwargs):
        from apps.expenses.models import Expense
        from apps.expenses.services import record_expense

        defaults = {"description": "Тестов разход"}
        expense = Expense(
            building=fund.building,
            fund=fund,
            category=category or make_category(),
            spent_on=spent_on,
            amount=amount,
            **{**defaults, **kwargs},
        )
        return record_expense(expense, user=user).expense

    return make
