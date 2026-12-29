# Connectors: Monday.com + SIS flat-file

## Honesty rule

An unconfigured integration reports **not configured** and syncs nothing.
The deterministic local fakes exist for tests/demos only and are reachable
only with `CONNECTORS_ALLOW_LOCAL_FAKES=1`. Never set that flag in
production: a fake "success" is worse than a loud refusal.

## Monday.com (real GraphQL transport)

Environment (or Django settings of the same name):

| Variable | Meaning |
|---|---|
| `MONDAY_API_TOKEN` | Monday API token. Sent as `Authorization: <token>` to `https://api.monday.com/v2`. |
| `MONDAY_BOARD_ID` | Default board id (a connector row's `settings_json.board_id` wins). |
| `MONDAY_WEBHOOK_SECRET` | Shared secret for inbound webhook HMAC verification (see below). |
| `CONNECTORS_ALLOW_LOCAL_FAKES` | `1` enables local fakes (tests/demos only). |

Behaviour:

- **Pull** (`POST /api/connectors/monday/sync/` `{"direction":"pull","entity":"item"}`):
  queries the board's `items_page` (paginated, 100/page). Each item's name
  and non-empty column values become fields keyed by slugified column title
  (e.g. column "Compliance Item" → `compliance_item`), then flow through the
  stored `SyncMapping`s exactly as before.
- **Push** (`{"direction":"push","entity":"..."}`): driven by the connector
  row's `settings_json` — `push_item_id` + `push_body` → `create_update`;
  `push_item_id` + `push_column_values` (object of column id → value) →
  `change_multiple_column_values`; `push_item_name` (+ optional
  `push_column_values`) → `create_item`. With none of these set the push
  reports a `monday_push_not_configured` skip, not a fake success.
- **Status**: `GET /api/connectors/status/` (all systems) and
  `GET /api/connectors/monday/status/` — `state` is `configured`,
  `local_fake`, or `not_configured`, with `missing_config`, board id,
  last sync time and last sync result (from the audit trail). Admin
  (`tenant.manage`) only. Sync while unconfigured returns **503**
  `{"code": "not_configured", ...}`.
- **Webhook**: `POST /api/connectors/monday/webhook/`. Monday's
  registration challenge (`{"challenge": "..."}`) is echoed back. Real
  Monday event payloads (`{"event": {...}}`) are accepted; the dedupe key
  is derived from board/item/type/triggerTime when no delivery id is sent,
  so retries ingest once. When `MONDAY_WEBHOOK_SECRET` (or the legacy
  `CONNECTORS_INBOUND_WEBHOOK_SECRET`) is set, deliveries must carry
  `X-Aviato-Signature`: hex HMAC-SHA256 of the exact body bytes with that
  secret; failures are 401 and audited.

Banner / PeopleSoft / Workday Student / SAP adapters have **no real
transport yet**; without the fake flag they report `not_configured`. Use
the SIS flat-file import below for roster data.

## SIS flat-file import (Snapshot-style)

Import order is users → courses → enrolments. Every row is reported as
created / updated / skipped (unchanged) / error with a message; re-running
the same files is idempotent.

Entry points:

- API: `POST /api/connectors/sis/import/` (admin) — multipart files
  `users`, `courses`, `enrolments`, or JSON `users_csv`, `courses_csv`,
  `enrolments_csv`; optional `dry_run`. Returns the import report.
- Scheduled sync: `python manage.py sync_sis_flatfile --dir /srv/sis/in`
  (`--dry-run`, `--allow-errors`). Prints the JSON report and exits
  non-zero if any row errored, so cron alerting notices partial imports.

### users.csv

```csv
external_id,email,first_name,last_name,role,status
SIS-1001,ada@example.edu,Ada,Lovelace,student,active
SIS-1002,grace@example.edu,Grace,Hopper,instructor,active
```

- Required: `email` (or `username`). `external_id` is stored as `staff_id`.
- Upsert key: `external_id` first, else email (case-insensitive).
- `role` must be a platform role (default `student`); `status`/`is_active`
  accepts active/inactive/true/false/1/0.
- Created users get an **unusable password** — they set one via the normal
  invitation/password-reset flow. No password is ever invented or imported.

### courses.csv

```csv
course_code,title,description,credits,level,institution_short_name,term_code,section,offering_status,capacity,instructor_email
AV101,Avionics Fundamentals,,3,undergraduate,AATC,FA2026,01,open,30,grace@example.edu
```

- Required: `course_code` (or `code`/`external_id`) and `title`.
- Upsert key: institution + course_code. `institution_short_name` selects
  the institution; when blank the first institution is used (error if none
  exists or the named one does not).
- When `term_code` is present, a course offering is upserted by
  course + term + section (`section` default `01`). Add `session_code` if a
  term code exists in more than one session. `offering_status` is one of
  draft/open/closed/complete/cancelled (default open).
- `instructor_email` must match an existing user, or the row errors.

### enrolments.csv (enrollments.csv also accepted)

```csv
user_external_id,email,course_code,term_code,section,status
SIS-1001,,AV101,FA2026,01,enrolled
```

- Required: `user_external_id` (or `email`/`username`) and `course_code`.
  The user must already exist (import users first) with role `student`.
- Offering resolution: course_code, narrowed by `term_code`/`section` when
  given; zero or multiple matches are per-row errors, never a guess.
- `status`: enrolled/active → active; dropped, completed, waitlisted,
  incomplete as-is. Upsert key: student + offering.

## Grade export (SIS push format)

Published grades only, latest published version per student + offering:

```csv
external_id,username,course_code,term_code,section,total_score,letter_grade,state,version,published_at
SIS-1001,ada@example.edu,AV101,FA2026,01,87.50,B,published,1,2026-12-20T10:00:00+00:00
```

- API: `GET /api/connectors/sis/grades/export/?course_code=&term_code=`
  (admin) — CSV download.
- Command: `python manage.py export_sis_grades --output grades.csv`
  (stdout when `--output` is omitted; `--course-code`, `--term-code`).

## Dev database repair: connectors tables missing although migrations say applied

**Symptom:** as superadmin, `GET /api/v1/connectors/`,
`/api/v1/connectors/status/` and `/api/v1/connectors/monday/status/` return
500 with `ProgrammingError: relation "connectors_externalconnector" does not
exist`. The Tool Connectors page then shows errors or empty data.

**Cause:** `django_migrations` marks `connectors` 0001, 0002 and 0003 as
applied (2026-10-07), but only the two tables from 0003 exist
(`connectors_outboundwebhookdelivery`, `connectors_webhooksubscription`).
The five tables from 0001–0002 (`connectors_externalconnector`,
`connectors_webhookeventdefinition`, `connectors_syncmapping`,
`connectors_incomingwebhook`, `connectors_syncedexternalitem`) are missing.
0001 and 0002 were recorded 46 ms apart, which is too fast to have created
them; they were most likely faked. The tables once existed only in the `test`
schema and were lost when that schema was dropped after the consolidation.
The migration rows stayed. The models and migration files are correct; only
the tables are missing.

**Fix (development database only; the five missing tables hold no data):**

```bash
# 1. Back up the database first (use the host/port/user from .env).
pg_dump -h localhost -p 5434 -U postgres -Fc -d full-lms -f backups/full-lms_before_connector_fix.dump

# 2. Stop Django on :8000.

# 3. Remove the three connectors migration marks. --fake touches no table.
.venv/Scripts/python.exe manage.py migrate connectors zero --fake
#    showmigrations connectors: all three must now be [ ].

# 4. Create the five missing tables for real (0001 and 0002 only).
.venv/Scripts/python.exe manage.py migrate connectors 0002

# 5. Mark 0003 applied again. Its two tables already exist and must not be re-created.
.venv/Scripts/python.exe manage.py migrate connectors 0003 --fake

# 6. Check: all three connectors rows are [X]; the other apps' pending migrations stay pending.
.venv/Scripts/python.exe manage.py showmigrations connectors
.venv/Scripts/python.exe manage.py migrate --plan
```

Start Django on :8000 again. As superadmin, `GET /api/v1/connectors/` and
`GET /api/v1/connectors/status/` must both return 200.

Do **not** run a bare `manage.py migrate` for this repair. The academic
0053, assessment 0021 and core_platform 0003 migrations are now applied in
the dev database (2026-12-29). A bare `manage.py migrate` can still apply
new pending migrations without review. Always name the app (`connectors`)
and the target migration. If the repair goes wrong, restore the dump from
step 1.

Applied to the dev database on 2026-12-29; the backup is kept at
`backups/full-lms_before_connector_fix.dump`.

**Related dev DB fix — stale `hospitality` 0002 row (2026-12-29):**
`django_migrations` had a row for `hospitality`
`0002_remove_guestfeedback_booking_and_more` (id 180, applied 2026-12-21
20:49), but no such migration file exists on disk. The app has only
`0001_initial.py` (generated 2026-12-22). The row was left over from an
earlier version of the app with a `GuestFeedback` model, which was later
removed. All `hospitality` tables exist and match the models. Django skips
applied rows with no migration file, so the row did no harm, but it was
removed after a backup
(`backups/full-lms_before_hospitality_row_check.dump`):

```sql
DELETE FROM django_migrations WHERE id = 180 AND app = 'hospitality' AND name = '0002_remove_guestfeedback_booking_and_more';
```

No table was touched. After the delete, `showmigrations hospitality` shows
only `[X] 0001_initial`, and `migrate --plan` shows no planned operations.

Source: `docs/consolidated-docs/06-DEPLOYMENT-RUNBOOK.md` §9.5 (dev appendix).
