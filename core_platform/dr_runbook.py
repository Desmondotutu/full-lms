"""
=============================================================================
AVIATOLMS — DISASTER RECOVERY RUNBOOK
=============================================================================
Phase 4 TG-4.4 | RPO: 15 minutes | RTO: 4 hours
Last updated: 2026-10-09
Owner: Platform Engineering

This module serves as the authoritative disaster recovery runbook for the
AviatoLMS single-application LMS platform.  It documents the backup strategy,
restoration procedures, verification steps, and escalation paths for
recovering from a database outage or data loss event.

--- Architecture Overview ---------------------------------------------------

AviatoLMS runs on PostgreSQL (Neon serverless) with a single 'public'
schema: one deployment, one schema (django-tenants schema-per-tenant
isolation was removed in the single-app switch).  Backups cover that whole
schema.

Backups are produced by:
  1. pg_dump -n public — logical dump of the one schema
  2. gzip compression
  3. Optional PGP encryption (for off-site / cold storage)
  4. SHA-256 checksum verification (a .sha256 companion file per artifact)

--- RPO / RTO Definitions ---------------------------------------------------

RPO (Recovery Point Objective): 15 minutes
  - Neon's Point-in-Time Recovery (PITR) is the primary safety net; logical
    backups from `backup_database public` supplement it.
  - Celery Beat runs the backup validation drill nightly at 01:00
    (core_platform.tasks.validate_backups_nightly): a real backup of the
    public schema followed by a dry-run restore. Corrupted backups are
    detected within a day instead of at incident time.

RTO (Recovery Time Objective): 4 hours
  - From detection of failure to verified restoration.
  - Includes: decision time, provisioning (if local fallback), restore,
    validation, DNS cutover.

--- Backup Schedule ---------------------------------------------------------

Frequency:  Nightly validation drill (Beat), plus manual backups on demand
Method:     Celery Beat periodic task (already configured) or manual CLI

  Celery Beat config (in CELERY_BEAT_SCHEDULE, flexicash/settings.py):
    {
        "validate-backups-nightly": {
            "task": "core_platform.tasks.validate_backups_nightly",
            "schedule": crontab(hour=1, minute=0),
            "options": {"queue": "ops"},
        },
    }

  Manual backup (what the drill runs):
    python manage.py backup_database public --output-dir /backups

  The drill calls `backup_database public`, locates the artifact, and validates
  it with `restore_database <file> --dry-run` (format + checksum, no DB writes).

Retention:
  - Drill backups: retain 48 hours
  - Daily backups: retain 30 days
  - Weekly backups: retain 12 weeks
  - Monthly backups: retain 12 months
  - Retention is enforced by a separate cleanup task (e.g., `cleanup_old_backups`).

--- Backup Verification -----------------------------------------------------

Weekly: Restore the latest backup into a staging schema (e.g.,
        '_dr_verify_staging') and run:
          1. Schema migration check (manage.py migrate)
          2. Row-count comparison against key tables (accounts_customuser,
             academic_course, academic_enrollment)
          3. Application-level smoke test (login, browse courses, submit
             a test assessment)

        Use:  python manage.py restore_database <latest_backup> --target-schema _dr_verify_staging

        If verification fails, escalate to the on-call engineer immediately.

--- Restoration Procedure (Step by Step) ------------------------------------

PREREQUISITES:
  - Access to the production environment (SSH or cloud console)
  - Database credentials (from environment or secrets manager)
  - The target backup file and its .sha256 companion
  - GPG private key (if backups are encrypted)

STEP 1 — ASSESS THE SITUATION
  a. Confirm the outage: Is the entire Neon instance down, or is specific
     data corrupted?
  b. Check https://status.neon.tech for platform-level incidents.
  c. Determine whether this is an instance outage or data-level corruption.

STEP 2 — CHOOSE THE RESTORE TARGET
  - If Neon is operational but data is corrupted:
      Restore directly into the affected schema (or a new schema).
  - If Neon is DOWN (platform-wide outage):
      Provision a local PostgreSQL instance (see "Neon Outage" section below).

STEP 3 — VERIFY THE BACKUP
  python manage.py restore_database /backups/<schema>_<timestamp>.sql.gz --dry-run

  This validates:
    - File exists and is non-empty
    - SHA-256 checksum matches
    - SQL format is parseable (CREATE TABLE statements detected)

STEP 4 — RESTORE THE SCHEMA
  a. Standard restore (single schema):
       python manage.py restore_database /backups/<file> --force

  b. If restoring into a staging schema for verification first:
       python manage.py restore_database /backups/<file> --target-schema _dr_verify_staging

STEP 5 — RUN MIGRATIONS
  The restore_database command automatically runs migrate after restore.
  If it fails (schema version mismatch), run manually:
    python manage.py migrate

STEP 6 — VALIDATE THE RESTORE
  a. Row counts:
       python manage.py shell -c "
         from accounts.models import CustomUser
         from academic.models import Course
         print('Users:', CustomUser.objects.count())
         print('Courses:', Course.objects.count())
       "
  b. Application health check:
       python manage.py health_check --json
  c. Smoke test the web interface.

STEP 7 — CUT OVER
  - If restoring into a local Postgres instance, update DNS / connection
    string to point at it.
  - Restart application servers to pick up any configuration changes.

STEP 8 — COMMUNICATE
  - Notify stakeholders (see Contact Info below).
  - Update the incident channel / status page.
  - Log a post-mortem timeline.

--- Single-Schema Recovery (vs. Full DR) ------------------------------------

The app is single-schema ('public'), so there is no per-tenant schema to
suspend. To pause writes without restoring first, lock the app down at the
app/infra layer (e.g., stop the workers/runserver, revoke DB credentials)
rather than touching a schema:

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

  b. Restore into the new instance:
       python manage.py restore_database "$(ls -t /backups/public_*.sql.gz | head -1)" --force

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

--- Artifact Layout ---------------------------------------------------------

Each `backup_database public` run produces:
  public_YYYYMMDD_HHMMSS.sql.gz       — gzip-compressed pg_dump of 'public'
  public_YYYYMMDD_HHMMSS.sql.gz.sha256 — companion checksum

`restore_database <file> --dry-run` validates the pair: file exists and is
non-empty, SHA-256 matches, and the SQL parses (CREATE TABLE detected).

--- Logging and Monitoring --------------------------------------------------

All backup/restore operations log to:
  - Console: structured JSON (via core_platform.observability.JsonFormatter)
  - Audit file: logs/audit.log (RotatingFileHandler, 10 MB x 30 files)

Key loggers:
  - core_platform.audit — backup/restore events
  - core_platform.management.commands.backup_database
  - core_platform.management.commands.restore_database

Monitor with:
  - Sentry alerts for ERROR-level events in these loggers
  - Celery task success rate (validate_backups_nightly should be >= 95%)
  - Disk usage on /backups volume
  - Drill failure count > 0 = alert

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
  SINGLE DATA SET     NEON INSTANCE DOWN
   |                    |
   v                    v
  Stop workers        Check status.neon.tech
  Restore from backup |
  Validate             > 4hr ETA?
  Resume service      /        \
                      YES        NO
                       |          |
                       v          v
                  Local PG     Wait & monitor
                  fallback
                       |
                       v
                  Provision PG
                  Restore public schema
                  Cut over DNS

  POST-RECOVERY
         |
         v
  Validate the restore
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
"""
