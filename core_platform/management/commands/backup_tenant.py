"""
Database backup with SHA-256 checksum and optional PGP encryption.

Usage:
    python manage.py backup_tenant <schema_name> [--output-dir <path>] [--encrypt] [--gpg-recipient <email>]

Creates a gzip-compressed pg_dump of the specified schema (for single-tenant mode, use 'public').
Naming: {schema_name}_{YYYYMMDD_HHMMSS}.sql.gz  (or .gpg if encrypted)
A companion .sha256 file is written alongside the backup.

Design:
- Calls pg_dump with -n <schema_name> for schema-level backup.
- Connection parameters are read from settings.DATABASES['default'].
- Schema names are validated against a safe regex before passing to subprocess.
- Audit events are logged to the 'core_platform.audit' logger.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import subprocess
from datetime import UTC, datetime

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

logger = logging.getLogger(__name__)
audit_logger = logging.getLogger("core_platform.audit")

# PostgreSQL unquoted identifier: letters, digits, underscore, max 63 chars
_SCHEMA_NAME_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]{0,62}$")
_PG_HOST_RE = re.compile(r"^[a-zA-Z0-9._-]+$")
_PG_PORT_RE = re.compile(r"^\d{1,5}$")
_PG_NAME_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*$")
_PG_USER_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*$")
_GPG_RECIPIENT_RE = re.compile(r"^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$")


def _validate_schema_name(schema_name: str) -> None:
    """Raise CommandError if schema_name is not a valid PostgreSQL identifier."""
    if not _SCHEMA_NAME_RE.match(schema_name):
        raise CommandError(
            f"Invalid schema name: {schema_name!r}. "
            f"Must match: letters, digits, underscore, 1-63 chars, start with letter/underscore."
        )


def _validate_gpg_recipient(email: str) -> None:
    """Raise CommandError if the GPG recipient email looks invalid."""
    if not _GPG_RECIPIENT_RE.match(email):
        raise CommandError(f"Invalid GPG recipient email: {email!r}.")


def _validate_pg_conn_params(host: str, port: str, dbname: str, user: str) -> None:
    """Validate connection parameters match expected formats."""
    if not _PG_HOST_RE.match(str(host)):
        raise CommandError(f"Invalid database host: {host!r}")
    if not _PG_PORT_RE.match(str(port)):
        raise CommandError(f"Invalid database port: {port!r}")
    if not _PG_NAME_RE.match(str(dbname)):
        raise CommandError(f"Invalid database name: {dbname!r}")
    if not _PG_USER_RE.match(str(user)):
        raise CommandError(f"Invalid database user: {user!r}")


def compute_sha256(filepath: str) -> str:
    """Compute the SHA-256 hex digest of a file."""
    sha = hashlib.sha256()
    with open(filepath, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            sha.update(chunk)
    return sha.hexdigest()


def write_checksum(filepath: str) -> str:
    """Write a .sha256 companion file and return the hex digest."""
    digest = compute_sha256(filepath)
    checksum_path = filepath + ".sha256"
    with open(checksum_path, "w", encoding="utf-8") as f:
        f.write(f"{digest}  {os.path.basename(filepath)}\n")
    return digest


def read_checksum(backup_file: str) -> tuple[str, str]:
    """
    Read a .sha256 companion file.  Returns (expected_digest, filename).
    Raises CommandError if the checksum file is missing or malformed.
    """
    checksum_path = backup_file + ".sha256"
    if not os.path.exists(checksum_path):
        raise CommandError(f"Checksum file not found: {checksum_path}")
    with open(checksum_path, encoding="utf-8") as f:
        line = f.readline().strip()
    parts = line.split()
    if len(parts) != 2:
        raise CommandError(f"Malformed checksum file: {checksum_path}")
    return parts[0], parts[1]


class Command(BaseCommand):
    help = __doc__

    def add_arguments(self, parser):
        parser.add_argument(
            "schema_name",
            help="Tenant schema name to back up (e.g. 'school_alpha').",
        )
        parser.add_argument(
            "--output-dir",
            default=os.path.join(settings.BASE_DIR, "backups"),
            help="Output directory for backup files.",
        )
        parser.add_argument(
            "--encrypt",
            action="store_true",
            default=False,
            help="PGP-encrypt the backup with GPG after compression.",
        )
        parser.add_argument(
            "--gpg-recipient",
            default="",
            help="GPG recipient email (required when --encrypt is used).",
        )

    def handle(self, **options):
        schema_name: str = options["schema_name"]
        output_dir: str = os.path.abspath(options["output_dir"])
        encrypt: bool = options["encrypt"]
        gpg_recipient: str = options["gpg_recipient"]

        # --- Validation -----------------------------------------------------------
        _validate_schema_name(schema_name)
        if encrypt:
            if not gpg_recipient:
                raise CommandError("--gpg-recipient is required when using --encrypt.")
            _validate_gpg_recipient(gpg_recipient)

        db_config = settings.DATABASES["default"]
        host = str(db_config.get("HOST", "localhost"))
        port = str(db_config.get("PORT", 5432))
        dbname = str(db_config.get("NAME", ""))
        user = str(db_config.get("USER", ""))
        password = db_config.get("PASSWORD") or os.getenv("PGPASSWORD", "")

        _validate_pg_conn_params(host, port, dbname, user)

        os.makedirs(output_dir, exist_ok=True)

        timestamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
        if encrypt:
            filename = f"{schema_name}_{timestamp}.sql.gz.gpg"
        else:
            filename = f"{schema_name}_{timestamp}.sql.gz"
        output_path = os.path.join(output_dir, filename)

        env = os.environ.copy()
        env["PGPASSWORD"] = password

        self.stdout.write(f"Backing up schema '{schema_name}' -> {output_path}")

        # --- Phase 1: pg_dump (uncompressed SQL to pipe) --------------------------
        # We dump to stdout and pipe through gzip ourselves so we can handle
        # gzip + optional gpg as a pipeline.
        pg_dump_cmd = [
            "pg_dump",
            "-h",
            host,
            "-p",
            port,
            "-U",
            user,
            "-d",
            dbname,
            "-n",
            schema_name,
            "--no-owner",
            "--no-acl",
            "--no-comments",
        ]

        self.stdout.write(
            f"  pg_dump -h {host} -p {port} -U {user} -d {dbname} -n {schema_name} | gzip ..."
        )

        try:
            # Run pg_dump, capturing stdout
            pg_dump_proc = subprocess.Popen(
                pg_dump_cmd,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )

            # --- Phase 2: gzip ---------------------------------------------------
            gzip_proc = subprocess.Popen(
                ["gzip", "-c"],
                stdin=pg_dump_proc.stdout,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            # Close pg_dump's stdout in our process so gzip gets SIGPIPE on finish
            if pg_dump_proc.stdout:
                pg_dump_proc.stdout.close()

            # --- Phase 3: optional gpg -------------------------------------------
            if encrypt:
                gpg_cmd = [
                    "gpg",
                    "--trust-model",
                    "always",
                    "--batch",
                    "--yes",
                    "--encrypt",
                    "--recipient",
                    gpg_recipient,
                    "--output",
                    output_path,
                ]
                gpg_proc = subprocess.run(
                    gpg_cmd,
                    stdin=gzip_proc.stdout,
                    capture_output=True,
                    timeout=600,
                    env=env,
                )
                if gzip_proc.stdout:
                    gzip_proc.stdout.close()

                pg_dump_stderr = pg_dump_proc.communicate()[1]
                gzip_proc.communicate()[1]

                if gpg_proc.returncode != 0:
                    raise CommandError(
                        f"gpg encryption failed: {gpg_proc.stderr.decode(errors='replace')[:500]}"
                    )
            else:
                # Write gzip output directly to file
                with open(output_path, "wb") as out_f:
                    for chunk in iter(lambda: gzip_proc.stdout.read(65536), b""):
                        out_f.write(chunk)

                pg_dump_stderr = pg_dump_proc.communicate()[1]
                gzip_proc.wait()

            # Check pg_dump for errors
            if pg_dump_proc.returncode != 0:
                err_text = (
                    pg_dump_stderr.decode(errors="replace") if pg_dump_stderr else "unknown error"
                )
                raise CommandError(
                    f"pg_dump failed (exit {pg_dump_proc.returncode}): {err_text[:500]}"
                )

        except subprocess.TimeoutExpired:
            raise CommandError("Backup timed out (600s limit).")
        except FileNotFoundError as exc:
            raise CommandError(f"Required tool not found: {exc}")

        # --- Post-backup: verify, checksum, log --------------------------------
        if not os.path.exists(output_path):
            raise CommandError(f"Backup file was not created: {output_path}")

        size_mb = os.path.getsize(output_path) / (1024 * 1024)
        if size_mb == 0:
            raise CommandError("Backup file is empty.")

        checksum = write_checksum(output_path)

        self.stdout.write(
            self.style.SUCCESS(f"  OK  {filename}  ({size_mb:.1f} MB, sha256={checksum[:16]}...)")
        )

        # Audit log
        audit_logger.info(
            "BACKUP | schema=%s | file=%s | size_mb=%.1f | sha256=%s | encrypted=%s",
            schema_name,
            filename,
            size_mb,
            checksum[:16],
            str(encrypt).lower(),
        )

        # Return info for programmatic use
        return {
            "schema_name": schema_name,
            "backup_file": output_path,
            "checksum": checksum,
            "size_mb": round(size_mb, 1),
            "encrypted": encrypt,
        }
