from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from apps.registry.models import Building
from apps.registry.reports import ideal_share_report, units_without_owner

from .import_units import share_line


class Command(BaseCommand):
    help = "Проверява регистъра: идеални части = 100% и обекти без собственик."

    def handle(self, *args, **options):
        today = timezone.localdate()
        buildings = Building.objects.all()
        if not buildings:
            self.stdout.write("Няма въведени сгради.")
            return
        problems = False
        for building in buildings:
            report = ideal_share_report(building)
            self.stdout.write(f"{building}: {share_line(report)}")
            self.stdout.write(
                f"  активни обекти: {report.units_count}; неактивни: {report.inactive_count} "
                f"({report.inactive_total} %)"
            )
            if not report.ok:
                problems = True
            orphans = units_without_owner(building, today)
            if orphans:
                problems = True
                self.stdout.write("  Обекти без собственик: " + ", ".join(str(u) for u in orphans))
        if problems:
            raise CommandError("Регистърът има проблеми.")
        self.stdout.write("Регистърът е наред.")
