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
