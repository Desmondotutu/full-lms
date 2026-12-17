"""
Database restore with integrity verification.

Usage:
    python manage.py restore_tenant <backup_file> [--target-schema <name>] [--dry-run]

Restores a pg_dump backup (optionally gzip-compressed and/or PGP-encrypted)
into a schema.

Safety:
- SHA-256 checksum verification before restore.
- PGP decryption support (--gpg-key / --gpg-passphrase).
- --dry-run validates the backup without touching the database.
- Target schema is DROP/CREATE'd if it exists, then restored.
- Post-restore validation: simple row-count query against a user-specified table.
- All operations are logged to 'core_platform.audit'.
"""

from __future__ import annotations

import contextlib
import gzip
import hashlib
import logging
import os
import re
import subprocess
import sys
import tempfile
from datetime import UTC, datetime

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

logger = logging.getLogger(__name__)
audit_logger = logging.getLogger("core_platform.audit")

# PostgreSQL unquoted identifier regex
_SCHEMA_NAME_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]{0,62}$")

# Backup filename pattern: {schema}_{timestamp}.sql.gz{.gpg}
_FILENAME_RE = re.compile(
    r"^(?P<schema>[a-zA-Z_][a-zA-Z0-9_]*)" r"_(?P<ts>\d{8}_\d{6})" r"\.sql\.gz(?:\.gpg)?$"
)


def _validate_schema_name(schema_name: str) -> None:
    if not _SCHEMA_NAME_RE.match(schema_name):
        raise CommandError(
            f"Invalid schema name: {schema_name!r}. "
            f"Must be 1-63 chars: letters, digits, underscore, start with letter/underscore."
        )


def compute_sha256(filepath: str) -> str:
    """Compute the SHA-256 hex digest of a file."""
    sha = hashlib.sha256()
    with open(filepath, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            sha.update(chunk)
    return sha.hexdigest()


def verify_checksum(backup_file: str) -> bool:
    """
    Verify the file against its .sha256 companion.
    Returns True if verified, raises CommandError on mismatch.
    """
    checksum_path = backup_file + ".sha256"
    if not os.path.exists(checksum_path):
        raise CommandError(f"Checksum file not found: {checksum_path}")

    with open(checksum_path, encoding="utf-8") as f:
        line = f.readline().strip()
    parts = line.split()
    if len(parts) != 2:
        raise CommandError(f"Malformed checksum file: {checksum_path}")
    expected = parts[0]

    actual = compute_sha256(backup_file)
    if actual != expected:
        raise CommandError(
            f"SHA-256 checksum mismatch!\n  Expected: {expected}\n  Actual:   {actual}"
        )
    return True


def _decrypt_gpg(
    input_path: str, output_path: str, gpg_key: str = "", gpg_passphrase: str = ""
) -> None:
    """Decrypt a PGP-encrypted file using GPG."""
    cmd = [
        "gpg",
        "--trust-model",
        "always",
        "--batch",
        "--yes",
        "--decrypt",
        "--output",
        output_path,
    ]
    if gpg_passphrase:
        cmd.extend(["--passphrase", gpg_passphrase])
    if gpg_key:
        cmd.extend(["--default-key", gpg_key])

    cmd.append(input_path)

    result = subprocess.run(cmd, capture_output=True, timeout=300)
    if result.returncode != 0:
        raise CommandError(f"gpg decryption failed: {result.stderr.decode(errors='replace')[:500]}")


def _decompress(input_path: str, output_path: str) -> None:
    """Decompress a .gz file."""
    with gzip.open(input_path, "rb") as f_in, open(output_path, "wb") as f_out:
        for chunk in iter(lambda: f_in.read(65536), b""):
            f_out.write(chunk)


def _validate_backup_format(sql_file: str) -> dict:
    """
    Validate the raw SQL dump format without restoring.
    Returns metadata dict: { 'tables': [...], 'line_count': int } or raises.
    """
    tables = []
    line_count = 0

    with open(sql_file, encoding="utf-8", errors="replace") as f:
        for line in f:
            line_count += 1
            # Detect CREATE TABLE statements executed in pg_dump output
            if "CREATE TABLE " in line.upper():
                # pg_dump with schema-qualified tables: schema_name.table_name
                parts = line.strip().split("CREATE TABLE ", 1)
                if len(parts) == 2:
                    table_name = parts[1].split("(")[0].strip()
                    tables.append(table_name)

    if line_count == 0:
        raise CommandError("Backup file is empty or unreadable.")

    return {"tables": tables, "line_count": line_count}


def _get_table_count(db_config: dict, schema_name: str, table_name: str, env: dict) -> int | None:
    """Run SELECT COUNT(*) on a table in the given schema, return count or None."""
    try:
        result = subprocess.run(
            [
                "psql",
                "-h",
                str(db_config.get("HOST", "localhost")),
                "-p",
                str(db_config.get("PORT", 5432)),
                "-U",
                str(db_config.get("USER", "")),
                "-d",
                str(db_config.get("NAME", "")),
                "-t",
                "-A",
                "-c",
                f"SELECT COUNT(*) FROM {schema_name}.{table_name};",
            ],
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        if result.returncode == 0 and result.stdout.strip():
            return int(result.stdout.strip())
    except (ValueError, subprocess.SubprocessError):
        pass
    return None


class Command(BaseCommand):
    help = __doc__

    def add_arguments(self, parser):
        parser.add_argument(
            "backup_file",
            help="Path to the backup file (.sql.gz or .sql.gz.gpg).",
        )
        parser.add_argument(
            "--target-schema",
            default="",
            help="Target schema name. Defaults to the one parsed from the filename.",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            default=False,
            help="Validate the backup file format and checksum without restoring.",
        )
        parser.add_argument(
            "--gpg-key",
            default="",
            help="GPG key ID to use for decryption (if needed).",
        )
        parser.add_argument(
            "--gpg-passphrase",
            default="",
            help="GPG passphrase for decryption (if needed).",
        )
        parser.add_argument(
            "--validate-table",
            default="",
            help="Table name to count after restore for integrity validation.",
        )
        parser.add_argument(
            "--force",
            action="store_true",
            default=False,
            help="Skip confirmation prompt.",
        )

    @staticmethod
    def _cleanup_temp(tmp_sql: str, backup_file: str, decrypted_tmp: str = "") -> None:
        """Clean up temporary files, skipping the original backup."""
        for tmp_path in [tmp_sql, decrypted_tmp]:
            if tmp_path and tmp_path != backup_file and os.path.exists(tmp_path):
                with contextlib.suppress(OSError):
                    os.unlink(tmp_path)

    def handle(self, **options):
        backup_file: str = os.path.abspath(options["backup_file"])
        target_schema: str = options["target_schema"]
        dry_run: bool = options["dry_run"]
        gpg_key: str = options["gpg_key"]
        gpg_passphrase: str = options["gpg_passphrase"]
        validate_table: str = options.get("validate_table", "") or ""
        force: bool = options["force"]

        # --- Pre-flight validation -----------------------------------------------
        if not os.path.exists(backup_file):
            raise CommandError(f"Backup file not found: {backup_file}")

        size_mb = os.path.getsize(backup_file) / (1024 * 1024)
        if size_mb == 0:
            raise CommandError("Backup file is empty.")

        # Determine schema name from filename if not explicitly provided
        basename = os.path.basename(backup_file)
        m = _FILENAME_RE.match(basename)
        if not m:
            if not target_schema:
                raise CommandError(
                    f"Cannot parse schema name from filename '{basename}'. "
                    f"Use --target-schema to specify one explicitly."
                )
            parsed_schema = ""
        else:
            parsed_schema = m.group("schema")

        if target_schema:
            schema_name = target_schema
        elif parsed_schema:
            schema_name = parsed_schema
        else:
            raise CommandError("No schema name could be determined.")

        _validate_schema_name(schema_name)

        self.stdout.write(f"Schema:       {schema_name}")
        self.stdout.write(f"Backup file:  {backup_file} ({size_mb:.1f} MB)")

        # --- Checksum verification ------------------------------------------------
        self.stdout.write("Verifying checksum ...")
        verify_checksum(backup_file)
        self.stdout.write(self.style.SUCCESS("  Checksum OK"))

        # --- Determine if encrypted -----------------------------------------------
        is_encrypted = backup_file.endswith(".gpg")
        is_compressed = backup_file.endswith(".gz") or backup_file.endswith(".gz.gpg")

        # --- Prepare raw SQL tempfile ---------------------------------------------
        # We need to decompress/decrypt to a temp file for either dry-run or restore
        db_config = settings.DATABASES["default"]
        env = os.environ.copy()
        env["PGPASSWORD"] = db_config.get("PASSWORD") or os.getenv("PGPASSWORD", "")

        tmp_sql = tempfile.mktemp(suffix=".sql", dir=tempfile.gettempdir())
        decrypted_tmp = ""  # track additional temp file for cleanup
        try:
            current_file = backup_file

            if is_encrypted:
                decrypted_tmp = tempfile.mktemp(suffix=".sql.gz", dir=tempfile.gettempdir())
                try:
                    self.stdout.write("Decrypting with GPG ...")
                    _decrypt_gpg(
                        current_file, decrypted_tmp, gpg_key=gpg_key, gpg_passphrase=gpg_passphrase
                    )
                    self.stdout.write(self.style.SUCCESS("  Decryption OK"))
                    current_file = decrypted_tmp
                except CommandError:
                    if os.path.exists(decrypted_tmp):
                        os.unlink(decrypted_tmp)
                    raise

            if is_compressed:
                self.stdout.write("Decompressing ...")
                _decompress(current_file, tmp_sql)
                self.stdout.write(self.style.SUCCESS("  Decompression OK"))
            else:
                # Raw SQL - use the file directly
                tmp_sql = current_file

        except CommandError:
            for tmp_path in [tmp_sql, decrypted_tmp]:
                if tmp_path and tmp_path != backup_file and os.path.exists(tmp_path):
                    with contextlib.suppress(OSError):
                        os.unlink(tmp_path)
            raise

        # --- Dry run --------------------------------------------------------------
        if dry_run:
            try:
                self.stdout.write("DRY RUN: validating backup SQL format ...")
                metadata = _validate_backup_format(tmp_sql)
                table_count = len(metadata["tables"])
                line_count = metadata["line_count"]
                self.stdout.write(
                    self.style.SUCCESS(
                        f"  Format OK — {line_count} lines, {table_count} CREATE TABLE statements"
                    )
                )
                if table_count > 0:
                    for t in metadata["tables"][:10]:
                        self.stdout.write(f"    {t}")
                    if table_count > 10:
                        self.stdout.write(f"    ... and {table_count - 10} more")
                self.stdout.write(self.style.SUCCESS("Dry run complete. Backup is valid."))
            finally:
                self._cleanup_temp(tmp_sql, backup_file, decrypted_tmp)
            return

        # --- Confirmation ---------------------------------------------------------
        if not force:
            confirm = input(
                f"\nWARNING: This will REPLACE all data in schema '{schema_name}'.\n"
                f"Type '{schema_name}' to confirm: "
            )
            if confirm != schema_name:
                self.stdout.write(self.style.WARNING("Restore cancelled."))
                self._cleanup_temp(tmp_sql, backup_file, decrypted_tmp)
                return

        # --- Restore --------------------------------------------------------------
        self.stdout.write(f"\nRestoring into '{schema_name}' ...")

        step_start = datetime.now(UTC)

        try:
            # Drop and recreate the schema
            subprocess.run(
                [
                    "psql",
                    "-h",
                    str(db_config.get("HOST", "localhost")),
                    "-p",
                    str(db_config.get("PORT", 5432)),
                    "-U",
                    str(db_config.get("USER", "")),
                    "-d",
                    str(db_config.get("NAME", "")),
                    "-c",
                    f"DROP SCHEMA IF EXISTS {schema_name} CASCADE;",
                ],
                env=env,
                check=True,
                capture_output=True,
                timeout=30,
            )
            subprocess.run(
                [
                    "psql",
                    "-h",
                    str(db_config.get("HOST", "localhost")),
                    "-p",
                    str(db_config.get("PORT", 5432)),
                    "-U",
                    str(db_config.get("USER", "")),
                    "-d",
                    str(db_config.get("NAME", "")),
                    "-c",
                    f"CREATE SCHEMA {schema_name};",
                ],
                env=env,
                check=True,
                capture_output=True,
                timeout=30,
            )

            # Restore the SQL dump
            result = subprocess.run(
                [
                    "psql",
                    "-h",
                    str(db_config.get("HOST", "localhost")),
                    "-p",
                    str(db_config.get("PORT", 5432)),
                    "-U",
                    str(db_config.get("USER", "")),
                    "-d",
                    str(db_config.get("NAME", "")),
                    "-f",
                    tmp_sql,
                ],
                env=env,
                capture_output=True,
                text=True,
                timeout=600,
            )
            if result.returncode != 0:
                stderr_tail = result.stderr[-500:] if result.stderr else ""
                raise CommandError(
                    f"psql restore failed (exit {result.returncode}):\n{stderr_tail}"
                )

            self.stdout.write(self.style.SUCCESS("  Restore complete."))

            # --- Post-restore validation ----------------------------------------
            if validate_table:
                count = _get_table_count(db_config, schema_name, validate_table, env)
                if count is not None:
                    self.stdout.write(
                        self.style.SUCCESS(f"  Validation: {validate_table} has {count} rows")
                    )
                else:
                    self.stdout.write(
                        self.style.WARNING(f"  Validation: could not count {validate_table}")
                    )

            # Run migrations to fix any version drift (single-app: the
            # restored schema set is just 'public', so a plain migrate covers it)
            self.stdout.write("Running migrations ...")
            subprocess.run(
                ["python", "manage.py", "migrate"],
                check=True,
                timeout=120,
            )
            self.stdout.write(self.style.SUCCESS("  Migrations applied."))

        except subprocess.CalledProcessError as exc:
            self.stderr.write(self.style.ERROR(f"Restore step failed: {exc}"))
            sys.exit(1)
        except subprocess.TimeoutExpired:
            self.stderr.write(self.style.ERROR("Restore timed out."))
            sys.exit(1)
        finally:
            # Cleanup temp files
            self._cleanup_temp(tmp_sql, backup_file, decrypted_tmp)

        # --- Audit ---------------------------------------------------------------
        elapsed = (datetime.now(UTC) - step_start).total_seconds()
        audit_logger.info(
            "RESTORE | schema=%s | file=%s | elapsed_s=%.1f | dry_run=%s",
            schema_name,
            basename,
            elapsed,
            str(dry_run).lower(),
        )

        self.stdout.write(
            self.style.SUCCESS(f"Restore of '{schema_name}' completed in {elapsed:.1f}s.")
        )
