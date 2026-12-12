from django.core.management.base import BaseCommand, CommandError

from apps.billing.models import Period
from apps.billing.services import BillingError, generate_charges
from apps.registry.models import Building


class Command(BaseCommand):
    help = "Начислява задълженията за месец (YYYY-MM). Идемпотентно; съществуващите не се променят."

    def add_arguments(self, parser):
        parser.add_argument("month", help="Месец във формат YYYY-MM.")
        parser.add_argument("--building", type=int, help="id на сграда (ако е повече от една).")
        parser.add_argument("--dry-run", action="store_true", help="Само показва резултата.")

    def _building(self, building_id):
        if building_id is not None:
            try:
                return Building.objects.get(pk=building_id)
            except Building.DoesNotExist:
                raise CommandError(f"Няма сграда с id {building_id}.") from None
        buildings = list(Building.objects.all()[:2])
        if not buildings:
            raise CommandError("Няма сгради.")
        if len(buildings) > 1:
            raise CommandError("Има няколко сгради — посочете --building ID.")
        return buildings[0]

    def handle(self, *args, **options):
        try:
            year, month = Period.parse(options["month"])
        except ValueError as exc:
            raise CommandError(str(exc)) from None
        building = self._building(options["building"])
        period = Period.objects.filter(year=year, month=month).first() or Period(
            year=year, month=month
        )
        dry_run = options["dry_run"]
        try:
            result = generate_charges(building, period, dry_run=dry_run)
        except BillingError as exc:
            raise CommandError(str(exc)) from exc

        if dry_run:
            self.stdout.write("dry-run: нищо не се записва.")
        for line in result.lines:
            self.stdout.write(
                f"{line.unit} | {line.charge_type} | {line.amount} | {line.basis} | {line.status}"
            )
        for error in result.errors:
            self.stdout.write(f"ГРЕШКА: {error}")
        for fund, total in result.fund_totals:
            self.stdout.write(f"Фонд {fund}: {total}")
        self.stdout.write(
            f"Нови: {len(result.new_lines)}, "
            f"съществуващи: {sum(1 for ln in result.lines if ln.status == 'exists')}, "
            f"разлики: {len(result.mismatches)} (не се променят)"
        )
        for line in result.mismatches:
            self.stdout.write(
                f"ВНИМАНИЕ: {line.unit} / {line.charge_type}: записано {line.existing_amount}, "
                f"изчислено {line.amount}"
            )
