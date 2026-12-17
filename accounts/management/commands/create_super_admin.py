import logging
from getpass import getpass

from django.core.management.base import BaseCommand

from accounts.models import CustomUser

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Create a global super admin (in the public schema)"

    def handle(self, *args, **options):
        try:
            self.stdout.write(self.style.NOTICE("=== Global Super Admin Details ==="))

            email = self._prompt("Email")
            first_name = self._prompt("First name")
            last_name = self._prompt("Last name")
            phone_number = self._prompt("Phone number")
            staff_id = self._prompt("Staff ID")
            password = self._get_password()

            if CustomUser.objects.filter(email=email).exists():
                self.stdout.write(
                    self.style.ERROR(f"❌ A user with the email '{email}' already exists.")
                )
                return

            user = CustomUser.objects.create_super_admin(
                email=email,
                password=password,
                first_name=first_name,
                last_name=last_name,
                phone_number=phone_number,
                staff_id=staff_id,
            )

            self.stdout.write(
                self.style.SUCCESS(f"✅ Successfully created global super admin: {user.email}")
            )

        except Exception as e:
            logger.exception("Failed to create global super admin")
            self.stderr.write(self.style.ERROR(f"❌ Error: {e}"))

    def _prompt(self, label):
        value = input(f"{label}: ").strip()
        while not value:
            print("This field is required.")
            value = input(f"{label}: ").strip()
        return value

    def _get_password(self):
        while True:
            password = getpass("Password: ")
            confirm = getpass("Confirm password: ")
            if not password:
                print("Password cannot be empty.")
            elif password != confirm:
                print("Passwords do not match. Please try again.")
            else:
                return password
