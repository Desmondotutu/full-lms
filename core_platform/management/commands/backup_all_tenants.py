"""
Phase 4 TG-4.4: Backup all tenant schemas and produce a manifest file.

Usage:
    python manage.py backup_all_tenants [--output-dir <path>] [--parallel N]

Lists all non-public schemas from the database, backs up each one via the
backup_tenant command, and writes a manifest file:

    backup_manifest_{YYYYMMDD_HHMMSS}.json

The manifest maps each schema name to its backup filename, file path,
SHA-256 checksum, size, and encryption status.

Parallel execution (--parallel N) spawns multiple subprocess workers to back
up schemas concurrently.  Each worker invokes `manage.py backup_tenant` in
its own process.
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime, timezone
from typing import Any, Dict, List

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from django_tenants.utils import get_tenant_model

logger = logging.getLogger(__name__)
audit_logger = logging.getLogger("core_platform.audit")

# Schemas to exclude from "all" backups
_EXCLUDED_SCHEMAS = {"public", "information_schema", "pg_catalog", "pg_toast"}


def _list_tenant_schemas() -> List[str]:
    """Return all schema names from the database excluding public/system schemas."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT schema_name FROM information_schema.schemata "
            "WHERE schema_name NOT IN %s "
            "ORDER BY schema_name;",
            [tuple(_EXCLUDED_SCHEMAS)],
        )
        return [row[0] for row in cursor.fetchall()]


def _backup_one_schema(
    schema_name: str,
    output_dir: str,
) -> Dict[str, Any]:
    """
    Run `manage.py backup_tenant` in a subprocess and return parsed result.
    Does NOT import Django models in the subprocess (each runs its own process).
    """
    manage_py = os.path.join(settings.BASE_DIR, "manage.py")
    cmd = [
        sys.executable,
        manage_py,
        "backup_tenant",
        schema_name,
        "--output-dir", output_dir,
    ]

    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=600,
    )

    if result.returncode != 0:
        return {
            "schema_name": schema_name,
            "status": "failed",
            "error": result.stderr[-500:] if result.stderr else "Unknown error",
        }

    # The backup_tenant command returns a dict printed to stdout.
    # We parse it from the last non-empty line (success output).
    return {
        "schema_name": schema_name,
        "status": "success",
        "stdout": result.stdout,
    }


class Command(BaseCommand):
    help = __doc__

    def add_arguments(self, parser):
        parser.add_argument(
            "--output-dir",
            default=os.path.join(settings.BASE_DIR, "backups"),
            help="Output directory for backup files.",
        )
        parser.add_argument(
            "--parallel",
            type=int,
            default=1,
            help="Number of parallel workers (default: 1 = sequential).",
        )

    def handle(self, **options):
        output_dir: str = os.path.abspath(options["output_dir"])
        parallel: int = options["parallel"]

        if parallel < 1:
            raise CommandError("--parallel must be >= 1")

        os.makedirs(output_dir, exist_ok=True)

        schemas = _list_tenant_schemas()

        if not schemas:
            self.stdout.write(self.style.WARNING("No tenant schemas found (excluding public/system)."))
            return

        self.stdout.write(f"Found {len(schemas)} tenant schema(s).")
        timestamp = datetime.now(timezone.utc)
        ts_str = timestamp.strftime("%Y%m%d_%H%M%S")

        # --- Back up each schema -------------------------------------------------
        results: List[Dict[str, Any]] = []

        if parallel > 1:
            self.stdout.write(f"Backing up in parallel with {parallel} workers ...")
            with ProcessPoolExecutor(max_workers=parallel) as executor:
                futures = {
                    executor.submit(_backup_one_schema, s, output_dir): s
                    for s in schemas
                }
                for future in as_completed(futures):
                    schema = futures[future]
                    try:
                        entry = future.result(timeout=600)
                    except Exception as exc:
                        entry = {
                            "schema_name": schema,
                            "status": "failed",
                            "error": str(exc),
                        }
                    results.append(entry)
                    status_mark = "OK" if entry["status"] == "success" else "FAIL"
                    self.stdout.write(
                        f"  [{status_mark}] {schema}"
                    )
        else:
            self.stdout.write("Backing up sequentially ...")
            for schema in schemas:
                self.stdout.write(f"  {schema} ...")
                entry = _backup_one_schema(schema, output_dir)
                results.append(entry)
                if entry["status"] == "failed":
                    self.stderr.write(
                        self.style.ERROR(f"    FAILED: {entry.get('error', '')[:200]}")
                    )
                else:
                    self.stdout.write(self.style.SUCCESS(f"    OK"))

        # --- Build manifest ------------------------------------------------------
        entries: List[Dict[str, Any]] = []
        success_count = 0
        fail_count = 0

        for r in results:
            if r["status"] == "failed":
                fail_count += 1
                entries.append({
                    "schema_name": r["schema_name"],
                    "status": "failed",
                    "error": r.get("error", ""),
                })
            else:
                success_count += 1
                # Find the actual backup file on disk
                schema = r["schema_name"]
                prefix = f"{schema}_"
                matching_files = sorted(
                    [
                        f for f in os.listdir(output_dir)
                        if f.startswith(prefix) and f.endswith((".sql.gz", ".sql.gz.gpg"))
                    ],
                    reverse=True,
                )
                if matching_files:
                    filename = matching_files[0]
                    filepath = os.path.join(output_dir, filename)
                    size_mb = round(os.path.getsize(filepath) / (1024 * 1024), 2)

                    # Read checksum
                    checksum = ""
                    checksum_path = filepath + ".sha256"
                    if os.path.exists(checksum_path):
                        with open(checksum_path, "r") as cf:
                            checksum = cf.readline().split()[0]

                    entries.append({
                        "schema_name": schema,
                        "status": "success",
                        "file": filename,
                        "path": filepath,
                        "size_mb": size_mb,
                        "sha256": checksum,
                        "encrypted": filename.endswith(".gpg"),
                    })
                else:
                    entries.append({
                        "schema_name": schema,
                        "status": "warning",
                        "error": "Backup file not found on disk.",
                    })

        manifest = {
            "manifest_version": "1.0",
            "generated_at": timestamp.isoformat(),
            "total_schemas": len(schemas),
            "successful": success_count,
            "failed": fail_count,
            "output_dir": output_dir,
            "entries": entries,
        }

        manifest_filename = f"backup_manifest_{ts_str}.json"
        manifest_path = os.path.join(output_dir, manifest_filename)
        with open(manifest_path, "w", encoding="utf-8") as f:
            json.dump(manifest, f, indent=2, default=str)

        self.stdout.write("")
        self.stdout.write(
            self.style.SUCCESS(
                f"Manifest: {manifest_path}"
            )
        )
        self.stdout.write(
            self.style.SUCCESS(
                f"Results:  {success_count} succeeded, {fail_count} failed "
                f"(out of {len(schemas)} schemas)"
            )
        )

        # Audit log
        audit_logger.info(
            "BACKUP_ALL | schemas=%d | success=%d | failed=%d | manifest=%s",
            len(schemas),
            success_count,
            fail_count,
            manifest_filename,
        )

        if fail_count > 0:
            sys.exit(1)
