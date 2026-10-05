"""
Re-chain the tamper-evident audit hash chain under the CURRENT algorithm.

One-time algorithm-migration tool (Sprint 3): rows written before
``core_platform.audit.compute_event_hash`` existed used a payload that
included a wall-clock timestamp, which cannot be reproduced after the fact —
the verifier would flag every legacy row as tampered even though it is not.

This command re-walks the chain oldest→newest and rewrites
``previous_hash``/``event_hash`` with the current algorithm, then appends an
``audit.chain_rechained`` event on the new chain so the migration itself is
part of the immutable record.

⚠ Run in a maintenance window: concurrent audit writes during the re-chain
would be re-hashed with a stale previous_hash. Dev/demo: safe anytime.
"""
from django.core.management.base import BaseCommand

from core_platform.audit import (
    AuditLogger, AuditEventSeverity, compute_event_hash, AUDIT_HASHED_FIELDS,
)


class Command(BaseCommand):
    help = "Re-chain audit event hashes with the current algorithm (audited)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--schema", default=None,
            help="Tenant schema to re-chain (omit = current/public schema).",
        )
        parser.add_argument(
            "--dry-run", action="store_true",
            help="Report what would change without writing.",
        )

    def handle(self, *args, **options):
        from django.db import connection

        schema = options.get("schema")
        if schema:
            connection.set_schema(schema)
            self.stdout.write(f"Set schema to '{schema}'.")

        from communications.models import AuditEvent

        dry_run = options["dry_run"]
        rows = list(AuditEvent.objects.all().order_by("created_at", "id"))
        previous_hash = "genesis"
        changed = 0
        for row in rows:
            row.previous_hash = previous_hash
            fields = {name: getattr(row, name) for name in AUDIT_HASHED_FIELDS}
            row.event_hash = compute_event_hash(previous_hash, fields)
            previous_hash = row.event_hash
            changed += 1

        if dry_run:
            self.stdout.write(f"Would re-chain {changed} events (dry run, nothing written).")
            return

        from django.db import transaction

        with transaction.atomic():
            for row in rows:
                # save() would need update_fields; bulk-ish loop is fine for
                # audit-sized tables (thousands of rows at most).
                AuditEvent.objects.filter(pk=row.pk).update(
                    previous_hash=row.previous_hash, event_hash=row.event_hash,
                )

        AuditLogger().log(
            actor=None or _system_actor(),
            action="audit.chain_rechained",
            target_type="audit_chain",
            target_id="rechain",
            severity=AuditEventSeverity.WARNING,
            metadata={"rechained": changed, "reason": "hash algorithm migration"},
        )
        self.stdout.write(self.style.SUCCESS(
            f"Re-chained {changed} events and appended the audit.chain_rechained marker."
        ))


def _system_actor():
    """A stable actor row for system-driven audit events."""
    from accounts.models.custom_user import CustomUser

    actor = CustomUser(id=0, email="system@aviatolms", role="system")
    return actor
