# AviatoLMS Platform Administrator Guide

## Overview

The Platform Administrator manages the multi-tenant AviatoLMS instance at the infrastructure level. You are responsible for creating and managing tenant organizations, configuring platform-wide settings, monitoring system health, and performing backup and restore operations. This guide covers the Django management commands and Django Admin interface used to operate the platform.

**Your role in the system:** `platform_admin` -- a global user in the public schema with `is_staff` and `is_superuser` permissions. You are the only role that can create and delete tenants.

---

## Getting Started

### Accessing the Platform

1. Navigate to your AviatoLMS public-domain URL.
2. Sign in with your platform admin email and password on the login page.
3. After authentication, the system routes you to the dashboard based on your role.
4. Platform administration is performed primarily through:
   - The **Django Admin** interface (public schema)
   - **Django management commands** run on the server via `python manage.py`
   - The **tenant-level admin panel** at the `/tenant-admin/` path (tenant-scoped)

### Key Concepts

| Concept | Description |
|---|---|
| **Public Schema** | The shared schema where tenant records, domain mappings, and global users live. Not visible to tenant users. |
| **Tenant Schema** | An isolated PostgreSQL schema (`schema_name = subdomain`) containing all data for one organization. |
| **Subdomain** | The unique URL subdomain that routes requests to a tenant (e.g., `school-a` routes to `school-a.yourdomain.com`). |
| **Account Number** | Auto-generated unique identifier for each tenant (format: `AC-XXXXXXXX`). |
| **Edition** | The feature tier: Starter, Professional, Institutional, or Enterprise. |

---

## Tenant Lifecycle Management

### 1. Create a Tenant

Tenants are created via the Django Admin interface (public schema).

**Procedure:**
1. Navigate to the Django Admin at `/admin/` on the public domain.
2. Go to **Tenants > Add Tenant**.
3. Fill in the required fields:
   - **Subdomain**: Short, lowercase, no spaces (e.g., `springfield-high`). This becomes the schema name.
   - **Organization Name**: Full institution name (e.g., "Springfield High School").
   - **Organization Email**: Administrative contact email.
   - **First Name / Last Name**: Primary contact person.
   - **Phone Number**: Contact phone.
   - **Billing Address** (optional): Physical address for records.
4. Set the **Edition**:
   - `starter` -- Basic LMS features, limited users
   - `professional` -- Full LMS + SRS + basic analytics
   - `institutional` -- Professional + AI features + advanced analytics
   - `enterprise` -- Full platform with custom configurations
5. Configure feature flags:
   - **Allow Instructor Course Creation** (`allow_instructor_course_creation`): If enabled, instructors can create and manage their own courses without admin intervention.
6. Set **Status** to `pending` (initial state) and leave `is_active` checked.
7. Click **Save**.

### 2. Provision the Tenant

After creation, provision the tenant schema and run migrations.

```bash
# Step 1: Create the PostgreSQL schema for the tenant
python manage.py create_tenant_schema <subdomain>

# Step 2: Run migrations on the new tenant schema
python manage.py migrate_schemas --schema <subdomain>
```

**Verification:** The tenant status in Django Admin should be updated to `active`. If the status shows `failed`, check the server logs for errors (usually database connection or schema creation issues).

### 3. Activate the Tenant

- In Django Admin, set the tenant's **Status** to `active`.
- Ensure `is_active` is checked.
- Create a **Domain** record: In Django Admin > **Domains**, add a domain entry mapping the tenant to its full domain name (e.g., `springfield-high.yourdomain.com`).

### 4. Branding Configuration

Each tenant can have custom branding set via Django Admin:

- **Logo**: Upload a logo image (appears in the header and login page).
- **Brand Color**: A hex color value (with alpha) using the color picker. This sets the primary accent color for the tenant's UI (e.g., `#1E40AF` for blue).

### 5. Suspend a Tenant

To temporarily disable access without deleting data:

1. In Django Admin, uncheck **is_active** for the tenant.
2. Users attempting to log in to the suspended tenant will be unable to authenticate.
3. All data remains intact in the schema.

### 6. Delete a Tenant

**WARNING: This is irreversible. Always take a backup first.**

```bash
# 1. Backup the tenant first
python manage.py backup_tenant <subdomain>

# 2. Delete from Django Admin (Tenants section)
#    OR via management command:
python manage.py delete_tenant <subdomain>
```

---

## User Management

### Creating Users

**Platform Admin users (public schema):**
```bash
# Via the Django shell or a custom management command
python manage.py create_super_admin --email admin@platform.com --first-name John \
  --last-name Doe --phone-number +1234567890 --staff-id PA-001
```

**Tenant-scoped users (instructors, students, registrars, observers):**
1. Log into the specific tenant's admin panel at `https://<subdomain>.yourdomain.com/tenant-admin/`.
2. Navigate to **Registered Users > Add Registered User**.
3. Fill in the fields:
   - **Email** (required, unique)
   - **First Name, Last Name**
   - **Phone Number**
   - **Staff ID** (required for staff roles)
   - **Role**: Choose from `tenant_admin`, `instructor`, `student`, `registrar`, or `observer`.
   - **Password**: Set a temporary password; the user will be prompted to change it.

### User Roles Reference

| Role | Code | Description | Has Admin Access? |
|---|---|---|---|
| Platform Admin | `platform_admin` | Full platform control across all tenants | Yes (global) |
| Tenant Admin | `tenant_admin` | Manages a single tenant organization | Yes (tenant-scoped) |
| Instructor | `instructor` | Creates/manages courses, grades students | No |
| Student | `student` | Enrolls in courses, takes assessments | No |
| Registrar | `registrar` | Manages enrollments and academic records | Limited |
| Observer | `observer` | Read-only access to course data | No |

### Resetting Passwords

1. In the tenant admin panel, find the user under **Registered Users**.
2. Click on the user record.
3. Use the password change form at the bottom of the edit page.
4. Set a new password. The user will use it on their next login.

### Deactivating Users

1. Find the user in the tenant admin panel.
2. Uncheck **is_active**.
3. The user will no longer be able to authenticate. Their historical data (enrollments, grades, SRS progress) is preserved.

---

## System Configuration

### Feature Flags for AI Capabilities

AI features are gated by feature flags, configurable through the **AI Infrastructure** page at `/ai` (tenant admin only). The platform defaults to **AI OFF** -- each capability must be explicitly enabled.

**Available capabilities (visible in the Feature Flags tab):**
- Writing evaluation
- Speaking evaluation
- Auto-generated SRS content
- Diagnostic recommendations

**Each flag has:**
- **Capability**: What the flag controls (e.g., `writing_evaluation`)
- **Scope**: `global` (tenant-wide) or per-course/per-offering
- **Enabled/Disabled toggle**: Toggle on/off with audit trail showing who changed it and when

**Important:** Always document the **Reason** field when enabling/disabling a flag. This appears in the audit log.

### Email Settings

Email configuration (SMTP host, port, credentials, from-address) is managed through Django settings (`settings.py`) and environment variables. Tenant-specific email templates are managed through the tenant admin.

### Branding

Per-tenant branding (logo and brand color) is configured in the Tenant model via Django Admin. The logo appears in the application header. The brand color controls the primary accent color throughout the UI (buttons, links, active states).

---

## Monitoring Dashboard Walkthrough

Access the tenant-level **Admin Dashboard** by logging in as a tenant admin and navigating to `/` (root).

### Dashboard Sections

1. **Stat Cards** (top): Total Users, Courses, Offerings, Active Enrollments
2. **Users by Role**: Breakdown of users by role type (tenant_admin, instructor, student, etc.)
3. **Course Offerings**: Each offering shows course code, course title, section, status (open/closed), instructor name, and enrollment capacity bar
4. **Recent Enrollments**: Latest student enrollments with student name, course, status, and date

The capacity bar uses color coding:
- Green: < 70% full
- Yellow: 70-89% full
- Red: 90%+ full (near capacity)

### Instructor Dashboard

Instructors see: Welcome message, My Courses count, Active Students count, their course offerings list, and their student roster.

### Student Dashboard

Students see: Active Courses count, Courses Completed, GPA, upcoming deadlines (yellow alert cards), active course list, and completed grades with letter grades.

---

## Backup and Restore Procedures

### Backing Up a Tenant

The `backup_tenant` management command creates a gzip-compressed `pg_dump` of a single tenant's schema with SHA-256 integrity verification.

```bash
# Basic backup
python manage.py backup_tenant <schema_name>

# With custom output directory
python manage.py backup_tenant <schema_name> --output-dir /path/to/backups

# With PGP encryption
python manage.py backup_tenant <schema_name> --encrypt --gpg-recipient admin@platform.com

# Backup all tenants
python manage.py backup_all_tenants
```

**Output files:**
- `<schema_name>_<YYYYMMDD_HHMMSS>.sql.gz` -- the compressed backup
- `<schema_name>_<YYYYMMDD_HHMMSS>.sql.gz.sha256` -- the checksum file

**What happens during backup:**
1. The schema name is validated against a safe regex.
2. `pg_dump` extracts only the tenant's schema (`-n <schema_name>`).
3. Output is piped through `gzip` for compression.
4. SHA-256 checksum is computed and written alongside the backup.
5. An audit event is logged to `core_platform.audit`.

### Restoring a Tenant

```bash
# Restore from a backup file
python manage.py restore_tenant /path/to/backups/<schema>_20260101_120000.sql.gz

# Dry run (validates without touching the database)
python manage.py restore_tenant /path/to/backup.sql.gz --dry-run

# Restore to a different schema (migration/copy)
python manage.py restore_tenant /path/to/backup.sql.gz --target-schema new_schema_name

# Validate a specific table row count after restore
python manage.py restore_tenant /path/to/backup.sql.gz --validate-table accounts_customuser
```

**What happens during restore:**
1. SHA-256 checksum is verified against the companion `.sha256` file.
2. If encrypted, the file is decrypted with GPG.
3. The backup is decompressed.
4. The target schema is **DROP CASCADE** then **CREATE SCHEMA**.
5. The SQL dump is restored via `psql`.
6. Migrations are run on the restored schema to fix version drift.
7. Optional post-restore table row count validation.

**Safety features:**
- Confirmation prompt (type the schema name to confirm) unless `--force` is used.
- `--dry-run` validates the backup format and checksum without modifying the database.
- All operations are audit-logged.

### Backup Schedule Recommendations

| Frequency | What | Retention |
|---|---|---|
| Daily | All active tenant schemas | 7 days |
| Weekly | All tenant schemas | 4 weeks |
| Monthly | All tenant schemas | 12 months |
| Pre-migration | Specific tenant being modified | Until migration verified |

---

## Troubleshooting Common Issues

### Tenant Provisioning Fails with "Setup Failed" Status

1. Check server logs for the `create_tenant_schema` command output.
2. Verify the PostgreSQL user has `CREATE SCHEMA` privileges.
3. Ensure database connection settings in `DATABASES['default']` are correct.
4. Check that `auto_create_schema = False` on the Tenant model (this is intentional to prevent timeouts).

### User Cannot Log In

1. Verify the user's email exists in the correct tenant schema.
2. Check `is_active` is `True` on the user record.
3. Check `is_email_verified` status (some configurations may require email verification).
4. Ensure the tenant `is_active` is `True`.
5. Confirm the user is accessing the correct subdomain URL.

### Tenant Data Not Visible After Restore

1. Run migrations on the restored schema: `python manage.py migrate_schemas --schema <schema_name>`
2. Verify the tenant's domain record points to the correct subdomain.
3. Clear the application cache if caching is enabled.

### AI Evaluations Not Running

1. Check the **AI Infrastructure > Feature Flags** tab (`/ai`) -- ensure the relevant capability is toggled ON.
2. Verify at least one AI model is registered in the **Models** tab with `deployment_status = active`.
3. Check the **Usage** tab for error statuses on recent calls.
4. Ensure the API keys for the AI provider are configured in environment variables.

### Backup Command Fails

1. Verify `pg_dump` is installed and accessible in the server's PATH.
2. Check that the schema name follows the required format (letters, digits, underscore, 1-63 chars).
3. Ensure the backup output directory exists and is writable.
4. For encrypted backups, verify `gpg` is installed and the recipient's public key is available in the keyring.
5. Check that the `PGPASSWORD` environment variable or database `PASSWORD` setting is correct.

### SRS Cards Not Appearing for Students

1. Verify decks exist and are marked `is_active = True`.
2. Check that the deck is not restricted to a specific course offering or language test that the student isn't enrolled in.
3. Verify `CardProgress` records exist for the student (initialized when they first view a deck).
4. Check the `next_review_at` date -- if it's in the future, cards won't appear as "due."

---

## FAQ

**Q: Can I change a tenant's subdomain after creation?**
A: Changing the subdomain requires updating both the Tenant record and the Domain record, plus running `migrate_schemas` to update the schema reference. This is a manual process and should be done with caution.

**Q: How do I add a custom domain for a tenant instead of a subdomain?**
A: Create a Domain record in the public schema with the custom domain (e.g., `lms.myschool.edu`) and ensure DNS points to your AviatoLMS server. The domain is matched by the django-tenants middleware.

**Q: Can I move users between tenants?**
A: Users are scoped to tenant schemas. Moving a user requires exporting their data, creating a new user in the target tenant, and importing. There is no built-in cross-tenant user migration command.

**Q: What editions support AI features?**
A: The `institutional` and `enterprise` editions include AI infrastructure features. Starter and Professional editions show the AI Infrastructure page but capabilities are limited by the edition's feature set.

**Q: How do I check how much storage a tenant is using?**
A: Run a database query against the tenant's schema to sum table sizes, or check the backup file sizes as a proxy. The backup files include the schema name and timestamp in the filename.

**Q: What happens when I suspend a tenant (is_active = False)?**
A: Users cannot log in. The database schema and all data remain intact. Re-enabling `is_active` restores access immediately. Enrollments, SRS schedules, and analytics snapshots will not update while the tenant is suspended.
