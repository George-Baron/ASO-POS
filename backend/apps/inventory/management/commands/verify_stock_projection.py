from django.core.management.base import BaseCommand, CommandError

from apps.inventory.services import ledger


class Command(BaseCommand):
    help = "Verify stock quantities and cost layers against the stock ledger. Exits non-zero on any mismatch."

    def add_arguments(self, parser):
        parser.add_argument("--company", type=int, default=None, help="Company id (default: all)")

    def handle(self, *args, company=None, **opts):
        drift = ledger.verify_projection(company)
        if not drift:
            self.stdout.write("Stock projection is healthy.")
            return
        for d in drift:
            self.stderr.write(str(d))
        raise CommandError(f"{len(drift)} mismatch(es) between the stock ledger and its projections.")
