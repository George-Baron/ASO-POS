from django.core.management.base import BaseCommand

from apps.reports.services.builder import run_due_schedules


class Command(BaseCommand):
    help = "Make every scheduled report that is due and save it in the document library. Run daily (for example from a Render cron job)."

    def handle(self, *args, **opts):
        results = run_due_schedules()
        for r in results:
            self.stdout.write(str(r))
        self.stdout.write(f"{len(results)} scheduled report(s) processed.")
