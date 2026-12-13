from datetime import date
from decimal import Decimal

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.registry.models import Building, Entrance, Occupancy, Person, Unit

D = Decimal

# (entrance, number, floor, kind, area_m2, ideal_share_pct, residents_count, owner email)
UNITS = [
    ("А", "1", 1, "apartment", D("60.00"), D("8.5000"), 2, "ivan@example.com"),
    ("А", "2", 1, "apartment", D("60.00"), D("8.5000"), 3, "maria@example.com"),
    ("А", "3", 2, "apartment", D("60.00"), D("8.5000"), 1, "petar@example.com"),
    ("А", "4", 2, "apartment", D("60.00"), D("8.5000"), 2, "elena@example.com"),
    ("А", "5", 3, "apartment", D("60.00"), D("8.5000"), 0, "georgi@example.com"),
    ("Б", "6", 3, "apartment", D("60.00"), D("8.5000"), 4, "anna@example.com"),
    ("А", "М1", 0, "shop", D("90.00"), D("12.0000"), 0, "ivan@example.com"),
    ("Б", "7", 1, "apartment", D("60.00"), D("8.5000"), 2, "maria@example.com"),
    ("Б", "8", 1, "apartment", D("60.00"), D("8.5000"), 1, "petar@example.com"),
    ("Б", "9", 2, "apartment", D("60.00"), D("8.5000"), 2, "elena@example.com"),
    ("Б", "10", 2, "apartment", D("60.00"), D("8.5000"), 3, "georgi@example.com"),
    ("Б", "Г1", -1, "garage", D("20.00"), D("3.0000"), 0, "anna@example.com"),
]
OWNERS = [
    ("Иван Тестов", "ivan@example.com"),
    ("Мария Тестова", "maria@example.com"),
    ("Петър Примеров", "petar@example.com"),
    ("Елена Примерова", "elena@example.com"),
    ("Георги Демов", "georgi@example.com"),
    ("Анна Демова", "anna@example.com"),
]
VALID_FROM = date(2026, 1, 1)


# (name, amount_mode, method, amount, frequency, fund, scope extras, due)
CHARGE_TYPES = [
    ("Поддръжка (демо)", "rate", "per_unit", D("10.00"), "monthly", "Поддръжка", {}, 10),
    (
        "Асансьор (демо)",
        "rate",
        "per_resident",
        D("2.00"),
        "monthly",
        "Поддръжка",
        {"scope": "filter", "min_floor": 1},
        10,
    ),
    ("Аварии (демо)", "rate", "per_unit", D("3.00"), "monthly", "Аварии", {}, 10),
    (
        "Ремонт на покрива (демо)",
        "total",
        "ideal_share",
        D("1200.00"),
        "once",
        "Ремонт и обновяване",
        {"due_date": date(2026, 2, 28)},
        None,
    ),
]


def seed_billing(building):
    from apps.billing.models import ChargeType
    from apps.billing.services import create_default_funds

    funds = {fund.name: fund for fund, _ in create_default_funds(building)}
    for name, mode, method, amount, frequency, fund, extra, due_day in CHARGE_TYPES:
        ChargeType.objects.get_or_create(
            building=building,
            name=name,
            defaults={
                "fund": funds[fund],
                "amount_mode": mode,
                "method": method,
                "amount": amount,
                "frequency": frequency,
                "valid_from": VALID_FROM,
                "due_day": due_day,
                **extra,
            },
        )


class Command(BaseCommand):
    help = "Създава фалшив демо блок (само за разработка)."

    def add_arguments(self, parser):
        parser.add_argument("--force", action="store_true", help="Пуска и при DEBUG=False.")

    def handle(self, *args, **options):
        if not settings.DEBUG and not options["force"]:
            raise CommandError(
                "seed_demo е само за разработка (DJANGO_DEBUG=1) или подайте --force."
            )
        with transaction.atomic():
            building, _ = Building.objects.get_or_create(
                name="Демо блок", defaults={"address": "ул. Примерна 1, Тестов град"}
            )
            entrances = {
                name: Entrance.objects.get_or_create(building=building, name=name)[0]
                for name in ("А", "Б")
            }
            people = {
                email: Person.objects.get_or_create(email=email, defaults={"full_name": name})[0]
                for name, email in OWNERS
            }
            tenant, _ = Person.objects.get_or_create(
                email="nikolay@example.com", defaults={"full_name": "Николай Наемателов"}
            )
            units = []
            for entrance, number, floor, kind, area, share, residents, owner in UNITS:
                unit, _ = Unit.objects.update_or_create(
                    entrance=entrances[entrance],
                    number=number,
                    defaults={
                        "floor": floor,
                        "kind": kind,
                        "area_m2": area,
                        "ideal_share_pct": share,
                        "residents_count": residents,
                    },
                )
                units.append(unit)
                Occupancy.objects.get_or_create(
                    unit=unit,
                    person=people[owner],
                    role=Occupancy.Role.OWNER,
                    valid_from=VALID_FROM,
                )
            Occupancy.objects.get_or_create(
                unit=units[0],
                person=tenant,
                role=Occupancy.Role.TENANT,
                valid_from=VALID_FROM,
            )
            seed_billing(building)
        self.stdout.write(f"Демо данни: {building} ({len(units)} обекта).")
