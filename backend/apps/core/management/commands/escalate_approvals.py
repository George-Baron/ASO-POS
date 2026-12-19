from django.core.management.base import BaseCommand

from apps.core.services import approvals


class Command(BaseCommand):
    help = "Alert about approvals that have waited longer than the company allows (run every hour or so)."

    def handle(self, *args, **opts):
        self.stdout.write(f"Escalated {approvals.escalate_overdue()} approval(s).")
