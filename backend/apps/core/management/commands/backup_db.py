from django.core.management.base import BaseCommand

from apps.core.services import backups


class Command(BaseCommand):
    help = "Take a database backup (run this on a schedule). Add --test to restore it into a scratch database and check it."

    def add_arguments(self, parser):
        parser.add_argument("--test", action="store_true")

    def handle(self, *args, **opts):
        run = backups.run_backup(actor=None, scheduled=True)
        if run.status != "ok":
            self.stderr.write(f"Backup failed: {run.error}")
            raise SystemExit(1)
        self.stdout.write(f"Backup {run.file_name} ({run.size_bytes} bytes)")
        if opts["test"]:
            from apps.core.models import User
            admin = User.objects.filter(is_superuser=True, is_active=True).first()
            r = backups.verify_restore(actor=admin, backup=run)
            self.stdout.write(f"Test restore: {'OK' if r.test_ok else 'FAILED'} - {r.test_result}")
            if not r.test_ok:
                raise SystemExit(1)
