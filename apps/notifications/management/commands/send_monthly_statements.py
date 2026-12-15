from django.core.management.base import BaseCommand, CommandError

from apps.notifications.statements import StatementError, send_statements
from apps.registry.models import Building


class Command(BaseCommand):
    help = (
        "Месечно извлечение по email: по едно писмо на акаунт. Повторно пускане за същия месец "
        "не праща втори път (освен с --resend). "
        "TODO: графикът (cron/timer) се решава от собственика."
    )

    def add_arguments(self, parser):
        parser.add_argument("--year", type=int, required=True)
        parser.add_argument("--month", type=int, required=True)
        parser.add_argument("--building", type=int, help="id на сграда (по подразбиране всички)")
        parser.add_argument("--dry-run", action="store_true", help="само показва получателите")
        parser.add_argument("--resend", action="store_true", help="праща и вече изпратените")

    def handle(self, *args, **options):
        building = None
        if options["building"] is not None:
            building = Building.objects.filter(pk=options["building"]).first()
            if building is None:
                raise CommandError(f"Няма сграда с id {options['building']}.")
        try:
            run = send_statements(
                options["year"],
                options["month"],
                building=building,
                resend=options["resend"],
                dry_run=options["dry_run"],
            )
        except StatementError as exc:
            raise CommandError(exc.message) from None
        if run.dry_run:
            self.stdout.write("dry-run: нищо не се изпраща.")
        for recipient in run.recipients:
            suffix = " — вече изпратено" if recipient.already_sent else ""
            self.stdout.write(
                f"{recipient.account.user.get_username()} {recipient.email}: "
                f"{len(recipient.units)} обекта{suffix}"
            )
        self.stdout.write(f"Писма: {run.queued}, вече изпратени: {run.skipped_already}")
