"""
Core-platform Celery tasks.

Suggested-features 5.4 — Automated Database Backup Validation & Restore
Drill: a nightly Beat task runs a real backup_tenant per active tenant
schema and validates the artifact with restore_tenant --dry-run (format +
checksum, no DB writes). Detects corrupted backups before an incident needs
them — proving RPO/RTO instead of assuming them.

Beat schedule lives in flexicash/settings.py CELERY_BEAT_SCHEDULE.
"""
import logging
import os
import tempfile

from celery import shared_task
from django.core.management import call_command

logger = logging.getLogger(__name__)

#: Tenants whose schemas are excluded from the drill (internal/sync schemas).
EXCLUDED_SCHEMAS = {"public", "information_schema"}


def _run_drill(output_dir: str) -> dict:
    from tenants.models import Tenant

    results = []
    for tenant in Tenant.objects.filter(is_active=True).exclude(
        schema_name__in=EXCLUDED_SCHEMAS
    ):
        schema = tenant.schema_name
        entry = {"schema": schema, "ok": False, "detail": ""}
        backup_path = None
        try:
            # 1. Real backup (pg_dump → gzip) into the scratch dir.
            call_command(
                "backup_tenant", schema,
                output_dir=output_dir,
                verbosity=0,
            )
            candidates = sorted(
                f for f in os.listdir(output_dir)
                if f.startswith(f"{schema}_") and f.endswith(".sql.gz")
            )
            if not candidates:
                raise RuntimeError("backup_tenant produced no artifact")
            backup_path = os.path.join(output_dir, candidates[-1])

            # 2. Validate format + checksum without touching the database.
            call_command(
                "restore_tenant", backup_path,
                dry_run=True,
                force=True,
                verbosity=0,
            )
            entry["ok"] = True
            entry["detail"] = f"validated {os.path.basename(backup_path)}"
        except Exception as exc:  # noqa: BLE001 — drill must continue per-tenant
            entry["detail"] = str(exc)[:500]
            logger.error("Backup validation drill failed for %s: %s", schema, exc)
        finally:
            if backup_path and os.path.exists(backup_path):
                try:
                    os.remove(backup_path)
                except OSError:
                    pass
        results.append(entry)

    failed = [r for r in results if not r["ok"]]
    if failed:
        logger.error("Backup drill failures: %s", failed)
    return {
        "checked": len(results),
        "failed": len(failed),
        "results": results,
    }


@shared_task(name="core_platform.tasks.validate_backups_nightly")
def validate_backups_nightly() -> dict:
    """Beat task: back up every active tenant and validate the artifact."""
    with tempfile.TemporaryDirectory(prefix="backup-drill-") as scratch:
        return _run_drill(scratch)