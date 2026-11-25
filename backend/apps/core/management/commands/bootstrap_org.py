import getpass

from django.core.management.base import BaseCommand, CommandError

from apps.core.services import bootstrap


class Command(BaseCommand):
    help = "Seed default roles and create the first organisation, company and platform administrator."

    def add_arguments(self, parser):
        parser.add_argument("--organisation", required=True)
        parser.add_argument("--company-code", required=True)
        parser.add_argument("--company-name", required=True)
        parser.add_argument("--admin-email", required=True)
        parser.add_argument("--currency", default="NGN")
        parser.add_argument("--password-stdin", action="store_true", help="Read the admin password from stdin.")

    def handle(self, *args, **o):
        if o["password_stdin"]:
            import sys

            password = sys.stdin.readline().rstrip("\n")
        else:
            password = getpass.getpass("Admin password: ")
        if len(password) < 12:
            raise CommandError("Password must be at least 12 characters.")
        user = bootstrap.bootstrap_organisation(
            organisation=o["organisation"], company_code=o["company_code"], company_name=o["company_name"],
            admin_email=o["admin_email"], admin_password=password, base_currency=o["currency"],
        )
        self.stdout.write(self.style.SUCCESS(f"Bootstrapped. Platform admin: {user.email}"))
