from django.core.management.base import BaseCommand, CommandError

from apps.core.exceptions import DomainError
from apps.core.models import RestoreRequest
from apps.core.services import backups


class Command(BaseCommand):
    help = "Restore an APPROVED restore request into a named database (a copy by default)."

    def add_arguments(self, parser):
        parser.add_argument("request_id", type=int)
        parser.add_argument("--target", required=True, help="Database name to restore into")
        parser.add_argument("--allow-live", action="store_true", help="Allow restoring over the live database")

    def handle(self, *args, **o):
        try:
            req = RestoreRequest.objects.select_related("backup", "decided_by").get(pk=o["request_id"])
            backups.restore_into(request=req, target_db=o["target"], allow_live=o["allow_live"])
        except (DomainError, RestoreRequest.DoesNotExist) as e:
            raise CommandError(getattr(e, "message", str(e))) from e
        self.stdout.write(f"Restored backup {req.backup.file_name} into {o['target']}.")
