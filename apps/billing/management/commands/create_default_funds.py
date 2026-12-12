from django.core.management.base import BaseCommand, CommandError

from apps.billing.services import create_default_funds
from apps.registry.models import Building


class Command(BaseCommand):
    help = (
        "Създава началните фондове на сграда (идемпотентно). Само за първоначална "
        "настройка: ако преименувате фонд и пуснете командата пак, началното име се създава отново."
    )

    def add_arguments(self, parser):
        parser.add_argument("building_id", type=int)

    def handle(self, *args, **options):
        building_id = options["building_id"]
        try:
            building = Building.objects.get(pk=building_id)
        except Building.DoesNotExist:
            raise CommandError(f"Няма сграда с id {building_id}.") from None
        for fund, created in create_default_funds(building):
            state = "създаден" if created else "вече съществува"
            self.stdout.write(f"{fund.name}: {state}")
