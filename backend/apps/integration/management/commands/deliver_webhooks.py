from django.core.management.base import BaseCommand

from apps.core import events
from apps.integration.services.webhooks import deliver_due


class Command(BaseCommand):
    help = "Hand new business events to webhook queues, then send every delivery that is due. Run every minute (for example from a Render cron job)."

    def handle(self, *args, **opts):
        n = events.dispatch_pending()
        self.stdout.write(f"{n} event(s) queued. {deliver_due()}")
