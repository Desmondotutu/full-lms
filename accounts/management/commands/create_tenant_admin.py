from django.core.management.base import BaseCommand
from django_tenants.utils import schema_context
from tenants.models import Tenant, Domain
from accounts.models import CustomUser
from communications.services.email_service import EmailService
from getpass import getpass
import logging

logger = logging.getLogger(__name__)

class Command(BaseCommand):
    help = 'Create a new tenant along with a tenant admin user'

    def handle(self, *args, **options):
        try:
            self.stdout.write(self.style.NOTICE("=== Tenant Details ==="))
            name = self._prompt("Tenant name")
            schema_name = self._prompt("Schema name (lowercase, no spaces)")
            domain_prefix = self._prompt("Domain prefix (for subdomain)")

            self.stdout.write(self.style.NOTICE("\n=== Tenant Admin Details ==="))
            email = self._prompt("Admin email")
            first_name = self._prompt("Admin first name")
            last_name = self._prompt("Admin last name")
            phone_number = self._prompt("Admin phone number")
            staff_id = self._prompt("Admin staff ID")

            password = self._get_password()

            # Create tenant
            tenant = Tenant(
                organization_name=name,
                schema_name=schema_name,
                organization_email=email
            )
            tenant.save()

            domain = Domain(
                domain=f"{domain_prefix}.localhost",
                tenant=tenant,
                is_primary=True
            )
            domain.save()

            self.stdout.write(self.style.SUCCESS(f"\nCreated tenant '{name}' (schema: {schema_name})"))

            # Create tenant admin user in tenant schema
            with schema_context(schema_name):
                user = CustomUser.objects.create_tenant_admin(
                    email=email,
                    password=password,
                    first_name=first_name,
                    last_name=last_name,
                    phone_number=phone_number,
                    staff_id=staff_id
                )
                self.stdout.write(self.style.SUCCESS(f"Created tenant admin: {user.email}"))

                # Send welcome email
                try:
                    email_service = EmailService()
                    email_service.send_welcome_email(tenant, user)
                    self.stdout.write(self.style.SUCCESS(f"Sent welcome email to {user.email}"))
                except Exception as e:
                    self.stderr.write(self.style.WARNING(f"Could not send welcome email: {e}"))

        except Exception as e:
            logger.exception("Failed to create tenant or tenant admin")
            self.stderr.write(self.style.ERROR(f"Error: {e}"))

    def _prompt(self, label):
        value = input(f"{label}: ").strip()
        while not value:
            print("This field is required.")
            value = input(f"{label}: ").strip()
        return value

    def _get_password(self):
        while True:
            password = getpass("Admin password: ")
            confirm = getpass("Confirm password: ")
            if not password:
                print("Password cannot be empty.")
            elif password != confirm:
                print("Passwords do not match. Please try again.")
            else:
                return password
