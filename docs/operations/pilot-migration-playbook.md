# AviatoLMS Pilot Migration Playbook

**Version:** v1.0 (Phase 4 -- TG-4.5)
**Date:** 2026-07-19
**Last Updated:** 2026-07-19
**Owner:** Platform Engineering
**Approval Required:** Engineering Manager + SRE Lead

---

## Table of Contents

1. [Overview](#overview)
2. [Pre-Migration Checklist](#pre-migration-checklist)
3. [Tenant Migration Procedure](#tenant-migration-procedure)
4. [Schema Verification](#schema-verification)
5. [DNS / Domain Cutover](#dns--domain-cutover)
6. [Go / No-Go Criteria](#go--no-go-criteria)
7. [Rollback Procedure](#rollback-procedure)
8. [Communication Templates](#communication-templates)
9. [Post-Migration Cleanup](#post-migration-cleanup)

---

## Overview

This playbook covers the end-to-end process for migrating a pilot tenant from the staging environment to production in the AviatoLMS multi-tenant platform. The platform uses PostgreSQL schemas (one per tenant) managed by django-tenants 3.10.2 on Django 6.0.

**Scope:** Single-tenant migration at a time during the pilot phase. Batch migration will be added post-pilot once the procedure is proven.

**Key Tools:**
- `backup_tenant` -- Per-schema pg_dump with SHA-256 checksum and optional PGP encryption.
- `restore_tenant` -- Decrypt, verify checksum, DROP/CREATE schema, restore, run migrations.
- `verify_tenant_data` -- Read-only data integrity pass/fail report (TG-4.5).
- `backup_all_tenants` -- Batch backup with manifest (parallel-capable).

**Approximate Duration:** 15-45 minutes per tenant depending on data volume.

---

## Pre-Migration Checklist

Complete every item before any tenant migration. Tick each box and record the timestamp and operator.

### Source (Staging) Environment

- [ ] **1.1** Confirm the tenant is in `active` status on staging:

  ```sql
  SELECT organization_name, schema_name, status FROM django_tenants_tenant
  WHERE schema_name = '<schema_name>';
  ```

- [ ] **1.2** Verify the staging environment is on the same code version as production (or a version whose migrations are fully compatible with production):

  ```bash
  # On staging
  python manage.py showmigrations --schema=<schema_name>
  ```

  ```bash
  # On production  (compare output)
  python manage.py showmigrations --plan | head -20
  ```

  All applied migration names must match. If production is ahead, staging must be migrated first.

- [ ] **1.3** Run the health check targeting the tenant:

  ```bash
  python manage.py health_check --tenant=<schema_name>
  ```

  Do not proceed if any component is unhealthy.

- [ ] **1.4** Verify no active assessment attempts exist for the tenant (these could lose in-progress data):

  ```sql
  SELECT COUNT(*) FROM <schema_name>.assessment_assessmentattempt
  WHERE status IN ('in_progress', 'submitted_uncommitted');
  ```

  If count > 0, coordinate with the tenant admin to have students submit or abandon attempts.

- [ ] **1.5** Take a fresh backup of the tenant on staging:

  ```bash
  python manage.py backup_tenant <schema_name> --output-dir=/tmp/pilot-migration/
  ```

  Record the backup filename, file size, and SHA-256 checksum:

  ```
  Backup file:     ____________________
  Size (MB):       ____________________
  SHA-256:         ____________________
  ```

- [ ] **1.6** Copy the backup and its `.sha256` companion to a location accessible from the production environment. Verify the checksum matches after transfer:

  ```bash
  # After copying
  sha256sum -c <backup_file>.sha256
  ```

### Target (Production) Environment

- [ ] **2.1** Confirm no existing schema with the target name exists on production:

  ```sql
  SELECT schema_name FROM information_schema.schemata
  WHERE schema_name = '<schema_name>';
  ```

  If a schema exists (e.g., from a previously aborted migration), confirm it is safe to drop.

- [ ] **2.2** Confirm the tenant exists in the `django_tenants_tenant` table on production with the correct status (should be `pending` or `active` if pre-provisioned):

  ```sql
  SELECT id, schema_name, organization_name, status, is_active
  FROM django_tenants_tenant
  WHERE schema_name = '<schema_name>';
  ```

  If the tenant row does not exist, it must be created before restoring data. Create it with `status='pending'`:

  ```sql
  INSERT INTO django_tenants_tenant (schema_name, organization_name, subdomain, status, is_active, created_on)
  VALUES ('<schema_name>', '<org_name>', '<subdomain>', 'pending', true, NOW());
  ```

- [ ] **2.3** Verify that the production database has sufficient disk space (at least 3x the backup file size for the restore + WAL):

  ```bash
  df -h /var/lib/postgresql/data
  ```

- [ ] **2.4** Confirm the target domain(s) are configured in the `django_tenants_domain` table on production:

  ```sql
  SELECT domain, is_primary FROM django_tenants_domain
  WHERE tenant_id = (SELECT id FROM django_tenants_tenant WHERE schema_name = '<schema_name>');
  ```

- [ ] **2.5** Notify the tenant admin at least 48 hours in advance (see [Communication Templates](#communication-templates), Template A).

- [ ] **2.6** Schedule a maintenance window. Record:

  ```
  Scheduled window start:   ____________________
  Scheduled window end:     ____________________
  Timezone:                 ____________________
  ```

### Go / No-Go Decision (Pre-Migration)

All items above must be checked. If any item fails, do **not** proceed -- resolve the issue and restart the checklist.

---

## Tenant Migration Procedure

Perform these steps during the scheduled maintenance window. Each step must complete successfully before moving to the next.

### Step 1: Set Tenant to Maintenance

Mark the tenant as inactive to prevent writes during migration:

```sql
-- On production
UPDATE django_tenants_tenant
SET is_active = false, status = 'creating'
WHERE schema_name = '<schema_name>';
```

### Step 2: Dry-Run the Restore

Validate the backup without modifying the database:

```bash
python manage.py restore_tenant \
    <backup_file> \
    --target-schema=<schema_name> \
    --dry-run
```

Expected output includes:
- `Checksum OK`
- `Format OK -- <N> lines, <M> CREATE TABLE statements`

If dry-run fails, the backup is corrupt or incompatible. Do not proceed.

### Step 3: Restore the Backup

```bash
python manage.py restore_tenant \
    <backup_file> \
    --target-schema=<schema_name> \
    --validate-table=accounts_customuser \
    --force
```

The `--force` flag skips the interactive confirmation prompt since this is a scripted procedure. The `--validate-table` flag requests a post-restore row count on a known table.

### Step 4: Run Schema Verification

```bash
python manage.py verify_tenant_data <schema_name>
```

All four check categories must pass:
1. Table row counts -- no query errors.
2. Foreign key integrity -- zero orphaned FKs.
3. Sequence integrity -- no sequences behind max IDs.
4. Expected data -- institution and user records present.

If any check fails, proceed to [Rollback Procedure](#rollback-procedure).

### Step 5: Verify Domain Configuration

Confirm the tenant domain records in production point correctly:

```sql
SELECT d.domain, d.is_primary, t.organization_name, t.schema_name
FROM django_tenants_domain d
JOIN django_tenants_tenant t ON d.tenant_id = t.id
WHERE t.schema_name = '<schema_name>';
```

### Step 6: Activate the Tenant

```sql
UPDATE django_tenants_tenant
SET is_active = true, status = 'active'
WHERE schema_name = '<schema_name>';
```

### Step 7: Smoke Test

Run these checks from the production application layer:

```bash
# Health check
curl -sf https://<tenant-domain>/health/ | python -m json.tool

# Login (using a known test account from tenant seed data)
curl -sf -X POST https://<tenant-domain>/api/auth/login/ \
    -H "Content-Type: application/json" \
    -d '{"email":"admin@aviato.test","password":"admin123"}'

# Access a tenant-scoped endpoint
curl -sf https://<tenant-domain>/api/courses/ \
    -H "Authorization: Bearer <token_from_login>"
```

If any smoke test fails, proceed to [Rollback Procedure](#rollback-procedure).

### Step 8: Notify Tenant

Send completion notice via [Template B](#communication-templates).

### Step 9: Archive Staging Data

Once the tenant is confirmed healthy in production:

```bash
# On staging, optionally keep the schema but mark it archived
# or drop it to free space
python manage.py shell -c "
from django.db import connection
connection.set_schema_to_public()
with connection.cursor() as c:
    c.execute('DROP SCHEMA IF EXISTS <schema_name> CASCADE')
"
```

**Wait 24 hours before dropping staging data** to allow a rollback window if issues surface late.

---

## Schema Verification

The `verify_tenant_data` management command performs four categories of read-only checks. Run it after every restore and periodically during production operations.

### Check Categories

| # | Category | What It Checks | Failure Implication |
|---|----------|----------------|---------------------|
| 1 | Row Counts | `SELECT COUNT(*)` on every tenant table | Tables missing from restore or query errors |
| 2 | FK Integrity | `LEFT JOIN ... WHERE parent.id IS NULL` for all known FK patterns | Orphaned child rows (incomplete restore or concurrent writes) |
| 3 | Sequences | Compare sequence `last_value` against `MAX(id)` for each table | Future inserts will conflict with existing primary keys |
| 4 | Expected Data | Verify `accounts_customuser` and `academic_institution` have >= 1 row | Tenant has no operational data |

### Manual Spot Checks

For additional confidence after automated verification:

```sql
-- Compare row counts between staging backup and production
-- Run on staging before backup:
SELECT 'accounts_customuser' AS tbl, COUNT(*) FROM <schema_name>.accounts_customuser
UNION ALL
SELECT 'academic_course', COUNT(*) FROM <schema_name>.academic_course
UNION ALL
SELECT 'academic_enrollment', COUNT(*) FROM <schema_name>.academic_enrollment
UNION ALL
SELECT 'academic_grade_record', COUNT(*) FROM <schema_name>.academic_grade_record
UNION ALL
SELECT 'assessment_assessment', COUNT(*) FROM <schema_name>.assessment_assessment
UNION ALL
SELECT 'assessment_assessmentattempt', COUNT(*) FROM <schema_name>.assessment_assessmentattempt;

-- Run on production after restore (compare numbers)
```

### Reset Sequences (Manual Fix)

If sequence verification reveals gaps (sequences behind max IDs), fix with:

```sql
SELECT setval('<schema_name>.<table_name>_id_seq',
    (SELECT COALESCE(MAX(id), 0) FROM <schema_name>.<table_name>),
    true)
FROM generate_series(1,1);
```

Run this for each stale sequence identified by `verify_tenant_data --json`, then re-verify.

---

## DNS / Domain Cutover

When migrating a tenant that uses a custom domain (e.g., `lms.someuniversity.edu`), coordinate DNS changes to minimize downtime.

### Prerequisites

- [ ] The custom domain is registered in `django_tenants_domain` on production.
- [ ] SSL certificate is provisioned for the custom domain on production (or wildcard is in place).
- [ ] The production load balancer / reverse proxy accepts traffic for the custom domain.

### Procedure (Minimal-Downtime Cutover)

#### Option A: Pre-Warm Production (Recommended)

This approach warms the production domain before cutting over DNS, achieving near-zero perceived downtime:

1. **Add a temporary host entry on a test machine** pointing the custom domain to the production IP:

   ```
   # /etc/hosts (or C:\Windows\System32\drivers\etc\hosts)
   <PRODUCTION_IP>    lms.someuniversity.edu
   ```

2. **Run smoke tests against production** using the custom domain (requests will route to production via the hosts entry).

3. **Once smoke tests pass, update DNS** to point the custom domain to the production IP:
   - Reduce the TTL on the DNS record to 60 seconds at least 1 hour before cutover.
   - Update the A or CNAME record to the production IP / hostname.
   - Verify propagation: `dig lms.someuniversity.edu +short`

4. **Verify SSL** in production after DNS propagates:

   ```bash
   curl -sfI https://lms.someuniversity.edu/health/
   ```

5. **Remove the temporary hosts entry** from the test machine.

#### Option B: Direct Cutover (Smaller Tenants)

For tenants with low traffic tolerance:

1. Schedule a 15-minute maintenance window.
2. Update DNS record to production IP.
3. Wait for TTL propagation (typically 5-10 minutes with a low TTL).
4. Run smoke tests.
5. End maintenance window.

### Subdomain Tenants (No Custom Domain)

For tenants using the platform's subdomain (e.g., `school.aviatolms.com`), no DNS change is needed if both staging and production share the same public domain -- the migration is purely a data move. If using separate staging/production domains:

1. Ensure the production subdomain routes to the production environment.
2. Verify the `django_tenants_domain` row on production has the correct production subdomain.

---

## Go / No-Go Criteria

### Pre-Migration Go Criteria (ALL must pass)

| # | Criterion | Verification |
|---|-----------|-------------|
| G1 | Staging tenant health is green | `health_check --tenant=<schema>` all components healthy |
| G2 | Staging and production share compatible migrations | `showmigrations` output matches |
| G3 | Backup created and checksum verified after transfer | `sha256sum -c` passes |
| G4 | No in-progress assessment attempts | Count is 0 on staging |
| G5 | Production target schema does not exist or is confirmed safe to drop | Query `information_schema.schemata` |
| G6 | Production database has sufficient disk space | 3x backup size free |
| G7 | Tenant admin notified and maintenance window confirmed | Email sent (Template A), acknowledgment received |
| G8 | Dry-run restore passes | `restore_tenant --dry-run` succeeds |

### Post-Migration Go Criteria (ALL must pass)

| # | Criterion | Verification |
|---|-----------|-------------|
| P1 | Restore completed without errors | `restore_tenant` exit code 0 |
| P2 | `verify_tenant_data` passes all checks | Exit code 0, all four categories green |
| P3 | Tenant status is active | `SELECT status FROM django_tenants_tenant WHERE schema_name = '<s>'` returns `active` |
| P4 | Health endpoint responds 200 | `curl -f https://<domain>/health/` |
| P5 | Login smoke test succeeds | Successful auth + token return |
| P6 | Course list endpoint returns data | Non-empty, valid JSON response |
| P7 | Row counts match between staging backup and production | Spot-check comparison passes |

If any post-migration criterion fails, execute the [rollback procedure](#rollback-procedure).

---

## Rollback Procedure

If any post-migration verification fails, revert to the pre-migration state.

### Immediate Rollback (Same Window)

1. **Deactivate the tenant on production:**

   ```sql
   UPDATE django_tenants_tenant
   SET is_active = false, status = 'failed'
   WHERE schema_name = '<schema_name>';
   ```

2. **Drop the migrated schema:**

   ```sql
   DROP SCHEMA IF EXISTS <schema_name> CASCADE;
   ```

3. **Re-point DNS** back to the staging environment if it was changed:

   ```
   # Revert A/CNAME record to staging IP
   # Restore original TTL
   ```

4. **Verify staging is still operational:**

   ```bash
   curl -sf https://<staging-domain>/health/
   ```

5. **Notify the tenant** via [Template C](#communication-templates).

6. **Conduct a brief post-mortem** within 24 hours:
   - What check failed?
   - Was it a backup issue, a restore issue, or a configuration issue?
   - What fix is needed before the next migration attempt?

### Delayed Rollback (Within 24 Hours)

If issues surface after the tenant has been active in production for a short period:

1. **Export any new data** written during the production window (if salvageable):

   ```sql
   -- Example: dump new enrollment rows written after migration
   COPY (SELECT * FROM <schema_name>.academic_enrollment
         WHERE created_at > '<migration_timestamp>')
   TO '/tmp/prod_new_enrollments.csv' CSV HEADER;
   ```

2. **Follow Immediate Rollback steps 1-4 above.**

3. **Re-import any salvaged data** back into staging if applicable.

4. **Notify tenant** with details of what was salvaged.

---

## Communication Templates

### Template A: Pre-Migration Notice (48+ hours before)

```
Subject: [AviatoLMS] Scheduled Migration for {ORGANIZATION_NAME} -- {DATE}

Dear {TENANT_ADMIN_NAME},

We are writing to inform you that your AviatoLMS instance
({SCHEMA_NAME}) will be migrated to our production environment
during the following maintenance window:

  Date:      {MIGRATION_DATE}
  Start:     {START_TIME} {TIMEZONE}
  End:       {END_TIME} {TIMEZONE}
  Duration:  30-45 minutes

During this window, your LMS will be unavailable for approximately
15-30 minutes. We recommend:
  - Notifying instructors and students to complete any in-progress
    assessments before the window begins.
  - Saving any unsaved work before the start time.

No action is required on your part. All data will be preserved
and verified as part of the migration process.

If this window poses a conflict, please reply to this email
within 24 hours and we will reschedule.

Thank you,
The AviatoLMS Platform Team
```

### Template B: Migration Complete

```
Subject: [AviatoLMS] Migration Complete -- {ORGANIZATION_NAME}

Dear {TENANT_ADMIN_NAME},

The migration of your AviatoLMS instance ({SCHEMA_NAME}) to our
production environment has been completed successfully.

  Completed at:  {COMPLETION_TIME} {TIMEZONE}
  Status:        SUCCESS
  Data verified: All integrity checks passed

Your LMS is now fully operational. Please log in and verify that
your courses, enrollments, and grade records appear as expected:

  URL: https://{TENANT_DOMAIN}/

If you encounter any issues, please reply to this email or contact
support at {SUPPORT_EMAIL}.

Thank you,
The AviatoLMS Platform Team
```

### Template C: Rollback Notification

```
Subject: [AviatoLMS] URGENT -- Migration Rolled Back for {ORGANIZATION_NAME}

Dear {TENANT_ADMIN_NAME},

During the scheduled migration of your AviatoLMS instance
({SCHEMA_NAME}) to our production environment, we encountered an
issue that required us to roll back the migration.

  Rollback completed at:  {ROLLBACK_TIME} {TIMEZONE}
  Issue summary:          {BRIEF_ISSUE_DESCRIPTION}

Your LMS remains fully operational on the staging environment:

  URL: https://{STAGING_DOMAIN}/

No data has been lost, and your instance is in the same state as
before the migration window began. We are investigating the root
cause and will follow up within 48 hours with a revised migration
schedule.

We apologize for the inconvenience. If you have any questions,
please contact {SUPPORT_EMAIL}.

Thank you,
The AviatoLMS Platform Team
```

---

## Post-Migration Cleanup

### 24-Hour Post-Migration Tasks

- [ ] **3.1** Confirm no errors in production logs for the migrated tenant in the preceding 24 hours.

- [ ] **3.2** Re-run `verify_tenant_data` as a periodic check:

  ```bash
  python manage.py verify_tenant_data <schema_name>
  ```

- [ ] **3.3** Drop the staging schema (after confirming 24 hours of healthy production operation):

  ```sql
  -- On staging
  DROP SCHEMA IF EXISTS <schema_name> CASCADE;
  ```

- [ ] **3.4** Verify the tenant admin has logged in successfully on production and confirmed data accuracy.

- [ ] **3.5** Archive the migration backup to long-term cold storage. Retain for 90 days.

### Metrics to Record

Record these for each migration for trend analysis and future capacity planning:

| Metric | Value |
|--------|-------|
| Backup size (MB) | |
| Backup creation time (s) | |
| Backup transfer time (s) | |
| Restore time (s) | |
| Verification time (s) | |
| Total migration time (min) | |
| Number of tables | |
| Total row count | |
| FK checks run / passed | |
| Sequence issues found | |
| Smoke test duration (s) | |
| Rollback required? (Y/N) | |
| Operator name | |

### Logging

Every migration run must log the following to the `core_platform.audit` log at INFO level:

```
MIGRATION | schema=<name> | backup=<file> | restore_duration_s=<N>
  | verify_passed=<true/false> | smoke_passed=<true/false>
  | operator=<name>
```

The `backup_tenant`, `restore_tenant`, and `verify_tenant_data` commands already emit these audit events. Ensure they are captured in your log aggregation system.

---

## Appendix: Quick-Reference Command Cheat Sheet

```bash
# --- Backup ---
python manage.py backup_tenant <schema> --output-dir=<dir>
python manage.py backup_tenant <schema> --output-dir=<dir> --encrypt --gpg-recipient=ops@aviatolms.com
python manage.py backup_all_tenants --output-dir=<dir> --parallel 4

# --- Restore ---
python manage.py restore_tenant <backup_file>.sql.gz --target-schema=<schema> --dry-run
python manage.py restore_tenant <backup_file>.sql.gz --target-schema=<schema> --validate-table=accounts_customuser --force

# --- Verify ---
python manage.py verify_tenant_data <schema>
python manage.py verify_tenant_data <schema> --json

# --- Health ---
python manage.py health_check --tenant=<schema>

# --- Manual SQL (PostgreSQL) ---
# List tenant schemas
SELECT schema_name FROM information_schema.schemata
WHERE schema_name NOT IN ('public', 'information_schema', 'pg_catalog', 'pg_toast');

# Tenant status
SELECT id, schema_name, organization_name, status, is_active
FROM django_tenants_tenant ORDER BY organization_name;

# Fix stale sequence
SELECT setval('<schema>.<table>_id_seq',
    (SELECT COALESCE(MAX(id), 0) FROM <schema>.<table>), true);

# Drop schema (staging cleanup)
DROP SCHEMA IF EXISTS <schema> CASCADE;
```
