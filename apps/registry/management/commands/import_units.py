from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.registry.importers import import_units
from apps.registry.models import Building
from apps.registry.reports import SHARE_TARGET


def share_line(report) -> str:
    mark = "✓" if report.ok else "⚠"
    return f"Идеални части: {report.total} % (разлика {report.diff}) {mark}"


class Command(BaseCommand):
    help = "Импортира обекти от CSV файл в сграда (upsert по вход + номер)."

    def add_arguments(self, parser):
        parser.add_argument("building_id", type=int)
        parser.add_argument("path")
        parser.add_argument("--dry-run", action="store_true", help="Само показва резултата.")

    def handle(self, *args, **options):
        building_id = options["building_id"]
        try:
            building = Building.objects.get(pk=building_id)
        except Building.DoesNotExist:
            raise CommandError(f"Няма сграда с id {building_id}.") from None
        try:
            data = Path(options["path"]).read_bytes()
        except OSError as exc:
            raise CommandError(f"Файлът не може да се прочете: {exc}") from exc

        dry_run = options["dry_run"]
        result = import_units(building, data, dry_run=dry_run)
        if not result.ok:
            for error in result.errors:
                where = f"ред {error.line}"
                if error.field:
                    where += f", поле {error.field}"
                self.stderr.write(f"{where}: {error.message}")
            raise CommandError(
                f"Импортът е отказан: {len(result.errors)} грешки. Нищо не е записано."
            )

        self.stdout.write(
            f"Нови: {result.created}, обновени: {result.updated}, без промяна: {result.unchanged}."
        )
        if result.entrances_created:
            self.stdout.write("Нови входове: " + ", ".join(result.entrances_created))
        if result.inactive_touched:
            self.stdout.write(
                "Внимание: обновени са неактивни обекти: " + ", ".join(result.inactive_touched)
            )
        line = share_line(result.share_report)
        if dry_run:
            line += " (dry-run, нищо не е записано)"
        self.stdout.write(line)
        if result.share_report.inactive_count:
            self.stdout.write(
                f"Неактивни обекти: {result.share_report.inactive_count} "
                f"({result.share_report.inactive_total} %, не се броят към {SHARE_TARGET} %)."
            )
