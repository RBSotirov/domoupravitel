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
