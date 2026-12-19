from django.core.management.base import BaseCommand, CommandError

from apps.core.models import Company
from apps.reports.selectors import release


class Command(BaseCommand):
    help = "Print the go-live readiness list for a company. With --strict, exits with an error while anything is open or waiting for a person."

    def add_arguments(self, parser):
        parser.add_argument("--company", type=int, required=True)
        parser.add_argument("--strict", action="store_true")

    def handle(self, *args, **o):
        if not Company.objects.unscoped().filter(pk=o["company"]).exists():
            raise CommandError("Unknown company.")
        items = release.checks(o["company"])
        mark = {"ok": "[ok]    ", "open": "[OPEN]  ", "person": "[PERSON]"}
        for i in items:
            self.stdout.write(f"{mark[i['status']]} {i['title']}: {i['detail']}")
        s = release.summary(items)
        self.stdout.write(f"\n{s['ok']} done, {s['open']} open, {s['person']} need a person's signature.")
        if o["strict"] and not s["ready"]:
            raise CommandError("Not ready to go live.")
