from django.core.management.base import BaseCommand

from apps.notifications.services import retry_pending


class Command(BaseCommand):
    help = "Праща чакащите и неуспешните писма (най-много NOTIFICATIONS_MAX_ATTEMPTS опита)."

    def handle(self, *args, **options):
        result = retry_pending()
        if result.not_configured:
            self.stdout.write(
                f"SMTP не е настроен — нищо не е изпратено (чакащи: {result.not_configured})."
            )
            return
        self.stdout.write(
            f"Изпратени: {result.sent}, неуспешни: {result.failed}, пропуснати: {result.skipped}"
        )
