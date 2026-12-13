from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError

from apps.payments.services import allocate_building
from apps.registry.models import Building


class Command(BaseCommand):
    help = "Преразпределя плащанията по задълженията, най-старото първо. Идемпотентно."

    def add_arguments(self, parser):
        parser.add_argument("--building", type=int, help="id на сграда (по подразбиране всички).")

    def handle(self, *args, **options):
        building_id = options["building"]
        buildings = Building.objects.order_by("pk")
        if building_id is not None:
            buildings = buildings.filter(pk=building_id)
            if not buildings.exists():
                raise CommandError(f"Няма сграда с id {building_id}.")
        created = increased = 0
        advance = Decimal("0.00")
        for building in buildings:
            for result in allocate_building(building):
                created += result.created
                increased += result.increased
                advance += result.advance
                if result.created or result.increased:
                    self.stdout.write(
                        f"{building} / {result.unit}: нови {result.created}, "
                        f"увеличени {result.increased}, разпределено {result.allocated}"
                    )
        self.stdout.write(
            f"Нови разпределения: {created}, увеличени: {increased}, аванс общо: {advance}"
        )
