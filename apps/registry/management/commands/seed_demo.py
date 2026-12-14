from datetime import date
from decimal import Decimal

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.accounts.demo import seed_owner_accounts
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
CENT = D("0.01")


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


def seed_payments(building, write):
    from apps.billing.models import Charge, Period
    from apps.billing.services import BillingError, generate_charges
    from apps.payments.models import Payment, PaymentMethod
    from apps.payments.services import PaymentError, cancel_payment, record_payment

    for month in (1, 2):
        try:
            generate_charges(building, Period(year=2026, month=month), dry_run=False)
        except BillingError as exc:
            write(f"Начисляване 2026-{month:02d} пропуснато: {exc}")

    def total(unit, months):
        charges = Charge.objects.filter(unit=unit, period__year=2026, period__month__in=months)
        return sum((c.amount for c in charges), D("0.00"))

    def get_unit(entrance, number):
        return Unit.objects.get(entrance__building=building, entrance__name=entrance, number=number)

    def pay(unit, note, amount, paid_on, method):
        if Payment.objects.filter(unit=unit, note=note).exists():
            return None
        owner = unit.owners_on(paid_on).first()
        payment = Payment(
            building=building,
            unit=unit,
            paid_on=paid_on,
            amount=amount,
            method=method,
            payer_name=owner.full_name if owner else "",
            note=note,
        )
        try:
            return record_payment(payment, user=None)
        except PaymentError as exc:
            write(f"Плащане „{note}“ пропуснато: {exc}")
            return None

    first = get_unit("А", "1")
    second = get_unit("А", "2")
    third = get_unit("А", "3")
    fourth = get_unit("А", "4")
    cash_unit = get_unit("Б", "6")
    pay(first, "Демо: пълно", total(first, [1]), date(2026, 2, 5), PaymentMethod.BANK)
    half = (total(second, [1]) / 2).quantize(CENT)
    pay(second, "Демо: частично", half, date(2026, 2, 5), PaymentMethod.OTHER)
    advance = total(third, [1, 2]) + D("50.00")
    pay(third, "Демо: аванс", advance, date(2026, 2, 6), PaymentMethod.BANK)
    pay(cash_unit, "Демо: в брой", total(cash_unit, [1]), date(2026, 2, 7), PaymentMethod.CASH)
    wrong = pay(fourth, "Демо: анулирано", D("20.00"), date(2026, 2, 8), PaymentMethod.BANK)
    if wrong is None:
        wrong = Payment.objects.filter(unit=fourth, note="Демо: анулирано").first()
    if wrong is not None and not wrong.is_cancelled:
        try:
            cancel_payment(wrong, user=None, reason="Демо: грешно въведено")
        except PaymentError as exc:
            write(f"Анулиране пропуснато: {exc}")


# (fund, amount): invented demo figures; the real opening balances are the treasurer's.
OPENING_BALANCES = [
    ("Поддръжка", D("100.00")),
    ("Аварии", D("50.00")),
    ("Ремонт и обновяване", D("300.00")),
]
CATEGORIES = ["Ток (демо)", "Почистване (демо)", "Асансьор (демо)"]
# (spent_on, description, fund, category, amount, method)
EXPENSES = [
    (date(2026, 1, 20), "Демо: ток 01.2026", "Поддръжка", "Ток (демо)", D("45.60"), "bank"),
    (
        date(2026, 1, 31),
        "Демо: почистване 01.2026",
        "Поддръжка",
        "Почистване (демо)",
        D("80.00"),
        "cash",
    ),
    (
        date(2026, 2, 15),
        "Демо: асансьор 02.2026",
        "Поддръжка",
        "Асансьор (демо)",
        D("120.00"),
        "bank",
    ),
    (date(2026, 2, 20), "Демо: ток 02.2026", "Поддръжка", "Ток (демо)", D("51.30"), "bank"),
    (
        date(2026, 2, 10),
        "Демо: грешен фонд",
        "Аварии",
        "Почистване (демо)",
        D("30.00"),
        "cash",
    ),
]
WRONG_EXPENSE = "Демо: грешен фонд"


def seed_expenses(building, write):
    from apps.billing.models import Fund
    from apps.expenses.models import Expense, ExpenseCategory, FundOpeningBalance
    from apps.expenses.services import ExpenseError, cancel_expense, record_expense

    categories = {name: ExpenseCategory.objects.get_or_create(name=name)[0] for name in CATEGORIES}
    funds = {fund.name: fund for fund in Fund.objects.filter(building=building)}
    for fund_name, amount in OPENING_BALANCES:
        if fund_name in funds:
            FundOpeningBalance.objects.get_or_create(
                fund=funds[fund_name],
                defaults={"as_of": date(2026, 1, 1), "amount": amount, "note": "Демо"},
            )
    for number, (spent_on, description, fund_name, category, amount, method) in enumerate(
        EXPENSES, start=1
    ):
        if fund_name not in funds or Expense.objects.filter(description=description).exists():
            continue
        expense = Expense(
            building=building,
            fund=funds[fund_name],
            category=categories[category],
            spent_on=spent_on,
            amount=amount,
            method=method,
            supplier="Демо Доставчик ЕООД",
            description=description,
            document_number=f"ДЕМО-{number:04d}",
        )
        try:
            record_expense(expense, user=None)
        except ExpenseError as exc:
            write(f"Разход „{description}“ пропуснат: {exc}")
    wrong = Expense.objects.filter(description=WRONG_EXPENSE, is_cancelled=False).first()
    if wrong is not None:
        try:
            cancel_expense(wrong, user=None, reason="Демо: грешно въведено")
        except ExpenseError as exc:
            write(f"Анулиране на разход пропуснато: {exc}")


def seed_community(building, write):
    from django.contrib.auth import get_user_model
    from django.utils import timezone

    from apps.billing.models import Fund
    from apps.community.models import Announcement, Issue, Repair
    from apps.community.services import CommunityError, save_repair, submit_issue
    from apps.expenses.models import Expense

    now = timezone.now()
    announcements = [
        ("Събрание на входа (демо)", "Събрание в понеделник от 19:00 ч. пред входа.", True),
        ("Почистване на мазето (демо)", "Моля, освободете общите части от лични вещи.", False),
    ]
    for title, body, pinned in announcements:
        Announcement.objects.get_or_create(
            building=building,
            title=title,
            defaults={"body": body, "is_pinned": pinned, "published_at": now},
        )

    funds = {fund.name: fund for fund in Fund.objects.filter(building=building)}
    lighting_expense = Expense.objects.filter(
        building=building, description=EXPENSES[0][1], is_cancelled=False
    ).first()
    repairs = []
    if lighting_expense is not None:
        repairs.append(
            (
                "Подмяна на осветление (демо)",
                {
                    "status": Repair.Status.DONE,
                    "fund": lighting_expense.fund,
                    "estimated_cost": lighting_expense.amount,
                    "actual_cost": lighting_expense.amount,
                    "description": "Подмяна на лампите в стълбището (демо).",
                },
                lighting_expense,
            )
        )
    if "Ремонт и обновяване" in funds:
        repairs.append(
            (
                "Ремонт на покрива (демо)",
                {
                    "status": Repair.Status.PROPOSED,
                    "fund": funds["Ремонт и обновяване"],
                    "estimated_cost": D("1200.00"),
                    "description": "Предложение за ремонт на покрива (демо).",
                },
                None,
            )
        )
    for title, values, expense in repairs:
        if Repair.objects.filter(building=building, title=title).exists():
            continue
        repair = Repair(building=building, title=title, **values)
        try:
            save_repair(repair, user=None, created=True)
        except CommunityError as exc:
            write(f"Ремонт „{title}“ пропуснат: {exc}")
            continue
        if expense is not None:
            repair.expenses.add(expense)

    User = get_user_model()
    issues = [
        ("demo-ivan", "Течащ кран (демо)", "Течащ кран в мазето", "А", "1"),
        ("demo-maria", "Развалена лампа (демо)", "асансьор, 5 ет. (демо)", None, None),
    ]
    for username, title, location, entrance, number in issues:
        user = User.objects.filter(username=username).first()
        if user is None:
            write(f"Сигнал „{title}“ пропуснат: няма демо собственик (само с DEBUG=1).")
            continue
        if Issue.objects.filter(building=building, title=title).exists():
            continue
        unit = None
        if number is not None:
            unit = Unit.objects.get(
                entrance__building=building, entrance__name=entrance, number=number
            )
        try:
            submit_issue(
                user=user,
                unit=unit,
                building=building,
                location=location,
                title=title,
                description="Описание на демо сигнал.",
                photo=None,
            )
        except CommunityError as exc:
            write(f"Сигнал „{title}“ пропуснат: {exc}")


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
            seed_payments(building, self.stdout.write)
            seed_expenses(building, self.stdout.write)
            accounts = seed_owner_accounts(self.stdout.write) if settings.DEBUG else []
            seed_community(building, self.stdout.write)
        self.stdout.write(f"Демо данни: {building} ({len(units)} обекта).")
        if accounts:
            self.stdout.write("Демо акаунти (само за разработка):")
            for username, password in accounts:
                self.stdout.write(f"  {username} / {password}")
