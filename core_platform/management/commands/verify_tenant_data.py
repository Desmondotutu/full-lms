"""Removed in the single-tenant cleanup (29 Dec 2026).

Renamed to ``verify_database_data`` — the platform is single-tenant, so the backup /
restore / verify commands are database commands, not tenant commands.
This tombstone exists because the snapshot push route cannot delete
files; running the old name fails loudly with the new name.
"""
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Removed: use verify_database_data instead (single-tenant cleanup)."

    def handle(self, *args, **options):
        raise CommandError(
            "verify_tenant_data was removed in the single-tenant cleanup; "
            "use verify_database_data instead."
        )
