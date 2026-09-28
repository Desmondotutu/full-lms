"""
=============================================================================
AVIATOLMS — DISASTER RECOVERY RUNBOOK
=============================================================================
Phase 4 TG-4.4 | RPO: 15 minutes | RTO: 4 hours
Last updated: 2026-07-19
Owner: Platform Engineering

This module serves as the authoritative disaster recovery runbook for the
AviatoLMS multi-tenant LMS platform.  It documents the backup strategy,
restoration procedures, verification steps, and escalation paths for
recovering from a database outage or data loss event.

--- Architecture Overview ---------------------------------------------------

AviatoLMS uses PostgreSQL (Neon serverless) with django-tenants for
schema-per-tenant data isolation.  Each tenant lives in its own PostgreSQL
schema within a single logical database.  Backups operate at the schema
level, isolating each tenant's data.

Backups are produced by:
  1. pg_dump -n <schema_name> — schema-level logical dump
  2. gzip compression
  3. Optional PGP encryption (for off-site / cold storage)
  4. SHA-256 checksum verification

--- RPO / RTO Definitions ---------------------------------------------------

RPO (Recovery Point Objective): 15 minutes
  - Backups run every 15 minutes via Celery Beat or system cron.
  - Maximum data loss: 15 minutes of transactions.
  - In practice, Neon's Point-in-Time Recovery (PITR) can supplement logical
    backups for sub-minute granularity if enabled.

RTO (Recovery Time Objective): 4 hours
  - From detection of failure to verified restoration.
  - Includes: decision time, provisioning (if local fallback), restore,
    validation, DNS cutover.

--- Backup Schedule ---------------------------------------------------------

Frequency:  Every 15 minutes
Method:    Celery Beat periodic task (recommended) or system cron

  Celery Beat config (add to CELERY_BEAT_SCHEDULE):
    {
        "backup-all-tenants": {
            "task": "core_platform.tasks.backup_all_tenants_task",
            "schedule": crontab(minute="*/15"),
            "options": {"queue": "backups"},
        },
    }

  Equivalent cron entry (if not using Celery Beat):
    */15 * * * * cd /app && python manage.py backup_all_tenants --output-dir /backups

  A Celery task wrapper (core_platform.tasks.backup_all_tenants_task) should
  call `call_command("backup_all_tenants", output_dir="/backups")`.

Retention:
  - 15-minute backups: retain 48 hours (192 files per schema)
  - Daily backups: retain 30 days
  - Weekly backups: retain 12 weeks
  - Monthly backups: retain 12 months
  - Retention is enforced by a separate cleanup task (e.g., `cleanup_old_backups`).

--- Backup Verification -----------------------------------------------------

Weekly: Restore the latest backup of a randomly selected tenant into a
        staging tenant schema (e.g., '_dr_verify_staging') and run:
          1. Schema migration check (manage.py migrate_schemas --schema _dr_verify_staging)
          2. Row-count comparison against key tables (accounts_customuser,
             academic_course, academic_enrollment)
          3. Application-level smoke test (login, browse courses, submit
             a test assessment)

        Use:  python manage.py restore_tenant <latest_backup> --target-schema _dr_verify_staging

        If verification fails, escalate to the on-call engineer immediately.

--- Restoration Procedure (Step by Step) ------------------------------------

PREREQUISITES:
  - Access to the production environment (SSH or cloud console)
  - Database credentials (from environment or secrets manager)
  - The target backup file and its .sha256 companion
  - GPG private key (if backups are encrypted)

STEP 1 — ASSESS THE SITUATION
  a. Confirm the outage: Is the entire Neon instance down, or a specific
     tenant schema corrupted?
  b. Check https://status.neon.tech for platform-level incidents.
  c. Determine if this is full DR (all tenants) or single-tenant recovery.

STEP 2 — CHOOSE THE RESTORE TARGET
  - If Neon is operational but data is corrupted:
      Restore directly into the affected schema (or a new schema).
  - If Neon is DOWN (platform-wide outage):
      Provision a local PostgreSQL instance (see "Neon Outage" section below).

STEP 3 — VERIFY THE BACKUP
  python manage.py restore_tenant /backups/<schema>_<timestamp>.sql.gz --dry-run

  This validates:
    - File exists and is non-empty
    - SHA-256 checksum matches
    - SQL format is parseable (CREATE TABLE statements detected)

STEP 4 — RESTORE THE SCHEMA
  a. For a single tenant:
       python manage.py restore_tenant /backups/<file> --target-schema <schema>

  b. For all tenants (from a manifest):
       Use the manifest file to locate each backup:
         jq -r '.entries[] | select(.status=="success") | .path' backup_manifest_*.json
       Then restore each one sequentially:
         for f in $(jq -r '.entries[].path' manifest.json); do
           python manage.py restore_tenant "$f" --force
         done

  c. If restoring to a NEW schema name (tenant migration):
       python manage.py restore_tenant /backups/<file> --target-schema <new_schema>

STEP 5 — RUN MIGRATIONS
  The restore_tenant command automatically runs migrate_schemas after restore.
  If it fails (schema version mismatch), run manually:
    python manage.py migrate_schemas --schema <schema_name>

STEP 6 — VALIDATE THE RESTORE
  a. Row counts:
       python manage.py shell -c "
         from django.db import connection
         connection.set_schema('<schema_name>')
         from accounts.models import CustomUser
         print('Users:', CustomUser.objects.count())
       "
  b. Application health check:
       python manage.py health_check --json
  c. Smoke test the tenant's web interface.

STEP 7 — CUT OVER
  - If using a new tenant schema name, update the Tenant record:
      UPDATE public.tenants_tenant SET schema_name='<new_schema>' WHERE schema_name='<old>';
  - If using a local Postgres instance, update DNS / connection string.
  - Restart application servers to pick up any configuration changes.

STEP 8 — COMMUNICATE
  - Notify stakeholders (see Contact Info below).
  - Update the incident channel / status page.
  - Log a post-mortem timeline.

--- Single-Tenant Recovery (vs. Full DR) ------------------------------------

If only one tenant's schema is corrupted (and Neon is operational):
  1. Suspend the tenant to prevent further writes:
       python manage.py shell -c "
         from tenants.models import Tenant
         t = Tenant.objects.get(schema_name='<corrupted>')
         t.is_active = False; t.save()
       "
  2. Restore from backup (same schema name).
  3. Validate.
  4. Reactivate: t.is_active = True; t.save()

--- What to Do If Neon Is Down --------------------------------------------

Scenario: Neon platform outage.  The hosted PostgreSQL instance is
unreachable.

Immediate actions (first 15 minutes):
  1. Check https://status.neon.tech for ETA.
  2. If the outage is expected to exceed the RTO (4 hours), initiate
     local Postgres fallback.

Local Postgres fallback procedure:

  a. Provision a PostgreSQL instance:
       - Docker:  docker run -d --name aviatolms-dr -p 5432:5432 \
                    -e POSTGRES_PASSWORD=<password> postgres:16
       - Or use a managed instance on AWS RDS / Supabase / Railway.

  b. Restore all schemas into the new instance:
       for f in $(ls -t /backups/*.sql.gz | head -20); do
         schema=$(basename "$f" | cut -d_ -f1)
         python manage.py restore_tenant "$f" --target-schema "$schema" --force
       done

  c. Update DATABASE_URL / settings to point to the new instance.

  d. Restart the application.

  e. Once Neon recovers, plan a reverse migration back.

--- Encryption & Key Management -------------------------------------------

If backups are encrypted with GPG (--encrypt --gpg-recipient):
  - The GPG private key MUST be stored securely offline (e.g., 1Password,
    HashiCorp Vault, or a hardware security module).
  - The passphrase should be stored separately from the key.
  - Test decryption monthly as part of the backup verification drill.
  - The restore command supports --gpg-key and --gpg-passphrase flags.

--- Manifest File Format ---------------------------------------------------

Each backup_all_tenants run produces a manifest:
  backup_manifest_YYYYMMDD_HHMMSS.json

Format:
  {
    "manifest_version": "1.0",
    "generated_at": "2026-07-19T12:00:00+00:00",
    "total_schemas": 12,
    "successful": 11,
    "failed": 1,
    "output_dir": "/backups",
    "entries": [
      {
        "schema_name": "school_alpha",
        "status": "success",
        "file": "school_alpha_20260719_120000.sql.gz",
        "path": "/backups/school_alpha_20260719_120000.sql.gz",
        "size_mb": 2.4,
        "sha256": "abc123...",
        "encrypted": false
      },
      ...
    ]
  }

--- Logging and Monitoring --------------------------------------------------

All backup/restore operations log to:
  - Console: structured JSON (via core_platform.observability.JsonFormatter)
  - Audit file: logs/audit.log (RotatingFileHandler, 10 MB x 30 files)

Key loggers:
  - core_platform.audit — backup/restore events
  - core_platform.management.commands.backup_tenant
  - core_platform.management.commands.restore_tenant
  - core_platform.management.commands.backup_all_tenants

Monitor with:
  - Sentry alerts for ERROR-level events in these loggers
  - Celery task success rate (backup_all_tenants should be >= 95%)
  - Disk usage on /backups volume
  - Backup manifest "failed" count > 0 = alert

--- Health Check ------------------------------------------------------------

Run from CLI:
  python manage.py health_check --json

Integrate with container health probes:
  - Liveness:  health_check exits 0/1
  - Readiness: health_check exits 0/1

--- Escalation Flowchart (text-based) ---------------------------------------

  INCIDENT DETECTED
  (alert, monitoring, user report)
         |
         v
  IS IT A DB ISSUE?
   /              \
  YES              NO -> Standard incident response
   |
   v
  SINGLE TENANT     ALL TENANTS / NEON DOWN
   |                    |
   v                    v
  Suspend tenant      Check status.neon.tech
  Restore from backup |
  Validate             > 4hr ETA?
  Reactivate           /        \
                      YES        NO
                       |          |
                       v          v
                  Local PG     Wait & monitor
                  fallback
                       |
                       v
                  Provision PG
                  Restore all
                  Cut over DNS

  POST-RECOVERY
         |
         v
  Validate all tenants
  Update status page
  Schedule post-mortem
  Document timeline

--- Contact Info (placeholders — fill in before production) -----------------

Role                    | Name          | Email                    | Phone
------------------------|---------------|--------------------------|--------------
Platform Lead           | [TBD]         | platform@aviatolms.com   | [TBD]
DBA / Infrastructure    | [TBD]         | infra@aviatolms.com      | [TBD]
Security Officer        | [TBD]         | security@aviatolms.com   | [TBD]
On-Call Engineer (P1)   | [TBD]         | oncall@aviatolms.com     | [TBD]
Neon Support            | —             | support@neon.tech        | https://status.neon.tech

--- Testing the DR Plan -----------------------------------------------------

Quarterly DR drills:
  1. Simulate Neon outage: block outbound traffic to Neon endpoint.
  2. Time the full restore to local Postgres.
  3. Verify the RTO (4 hours) is achievable.
  4. Document gaps and update this runbook.

Monthly backup verification:
  1. Pick a random backup from the last 7 days.
  2. Restore to a staging schema.
  3. Run the smoke test suite (at minimum: login, list courses, view grades).
  4. Log the result. If failure, escalate.

--- Related Documentation ---------------------------------------------------

- System Architecture: docs/architecture.md
- Deployment Guide: docs/deployment.md
- Security Incident Response: docs/security-ir.md
- Neon Documentation: https://neon.tech/docs
- django-tenants: https://django-tenants.readthedocs.io/
"""
