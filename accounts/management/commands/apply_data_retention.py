"""
Apply data retention: anonymize users inactive past the retention window
(GDPR storage-limitation / FERPA record disposition).

    python manage.py apply_data_retention            # dry run
    python manage.py apply_data_retention --execute  # really do it
"""
from django.core.management.base import BaseCommand

from accounts.services.privacy_service import anonymize_inactive_users


class Command(BaseCommand):
    help = "Anonymize users inactive past the data-retention window."

    def add_arguments(self, parser):
        parser.add_argument("--execute", action="store_true",
                            help="Actually anonymize (default is a dry run).")

    def handle(self, *args, **options):
        result = anonymize_inactive_users(dry_run=not options["execute"])
        label = "DRY RUN" if result.get("dry_run") else "EXECUTED"
        self.stdout.write(
            f"{label}: {result.get('candidates', 0)} candidate(s), "
            f"{result.get('anonymized', 0)} anonymized "
            f"(retention={result.get('retention_years', 'n/a')}y, "
            f"cutoff={result.get('cutoff', 'n/a')})"
        )
        for detail in result.get("details", []):
            self.stdout.write(f"    - user {detail['id']} → {detail['erased_email']}")
