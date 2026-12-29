"""Removed in the single-tenant cleanup (29 Dec 2026).

Renamed to ``restore_database`` — the platform is single-tenant, so the backup /
restore / verify commands are database commands, not tenant commands.
This tombstone exists because the snapshot push route cannot delete
files; running the old name fails loudly with the new name.
"""
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Removed: use restore_database instead (single-tenant cleanup)."

    def handle(self, *args, **options):
        raise CommandError(
            "restore_tenant was removed in the single-tenant cleanup; "
            "use restore_database instead."
        )
