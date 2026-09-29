"""
Apply per-tenant data retention: anonymize users inactive past the
retention window (GDPR storage-limitation / FERPA record disposition).

Run inside a specific schema:
    python manage.py apply_data_retention --schema demo
    python manage.py apply_data_retention --schema demo --execute   # really do it
Without --schema, sweeps every tenant schema.
"""
from django.core.management.base import BaseCommand
from django.db import connection

from accounts.services.privacy_service import anonymize_inactive_users


class Command(BaseCommand):
    help = "Anonymize users inactive past the tenant's data-retention window."

    def add_arguments(self, parser):
        parser.add_argument("--schema", help="Tenant schema to sweep (default: all tenants).")
        parser.add_argument("--execute", action="store_true",
                            help="Actually anonymize (default is a dry run).")

    def handle(self, *args, **options):
        from tenants.models import Tenant, Domain

        schemas = [options["schema"]] if options["schema"] else list(
            Tenant.objects.exclude(schema_name="public").values_list("schema_name", flat=True))

        for schema in schemas:
            connection.set_schema(schema)
            result = anonymize_inactive_users(dry_run=not options["execute"])
            label = "DRY RUN" if result.get("dry_run") else "EXECUTED"
            self.stdout.write(
                f"[{schema}] {label}: {result.get('candidates', 0)} candidate(s), "
                f"{result.get('anonymized', 0)} anonymized "
                f"(retention={result.get('retention_years', 'n/a')}y, "
                f"cutoff={result.get('cutoff', 'n/a')})"
            )
            for detail in result.get("details", []):
                self.stdout.write(f"    - user {detail['id']} → {detail['erased_email']}")
