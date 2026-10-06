# User Acceptance Test (UAT) Script — Unification Program

The acceptance walkthrough for a pilot tenant before go-live sign-off.
Run every scenario against the **staging** tenant with the seeded demo data
(`seed_tenant_data`), logged in as the named role. Every scenario has a
pass/fail checkbox — the sign-off sheet at the end needs all boxes ticked.

**Flags must be enabled before you start** (admin → feature flags):
`mcp.server`, `reports.regulatory_audit`, `certificates.anchoring`,
`flightrecords.offline_sync`.

**Browser:** any current Chrome/Edge/Firefox. **API scenarios:** use
`/api/docs/` (Swagger) with your session.

---

## A. Administrator scenarios

### A1 — AI provider onboarding (S23)
1. Open `/api/docs/`, authenticate as `admin@aviato.test`.
2. `POST /api/feature-flags/` is not needed — verify `mcp.server` exists and is **off**.
3. Register an AI provider key for `mistral` via the provider registry.
4. `GET /api/ai/provider-health/` — the provider appears with `keys.active ≥ 1`.
5. Add a second key at the same priority; confirm both show active.
**Pass:** ☐ health panel shows both keys, no errors.

### A2 — MCP agent door (S21)
1. As staff, `POST /api/mcp/` with `{"method": "tools/list"}` — eight tools.
2. Call a read tool (`students.list`) — succeeds, audited.
3. Attempt `certificates.request_run` (a mutating tool) — the call is
   held for approval instead of executing.
4. `GET /api/mcp/approvals/` — the pending request is listed.
5. Decide it as admin — the handler runs as the requesting principal and
   the outcome is recorded.
**Pass:** ☐ no tool executed without approval; both actions audited.

### A3 — Connector sync reconciliation (S22)
1. Register a Monday.com connector.
2. Run an outbound sync; read the reconciliation report.
3. Confirm `applied + skipped + errors` equals the number of fields synced
   and that every error carries a reason.
**Pass:** ☐ no silent drops; report is readable as a worklist.

## B. Instructor scenarios

### B1 — Offline capture replay (S24)
1. `POST /api/aviation/flight-log/sync/` with two captures (one naming an
   aircraft type that does not exist).
2. Confirm: 1 accepted, 1 error with the type named and a remediation.
3. Replay the *same* two captures.
4. Confirm: 0 accepted, 1 duplicate (idempotent), the same error.
**Pass:** ☐ replays never duplicate; the bad capture is always visible.

### B2 — AI draft with approval (S18)
1. Generate an assessment draft for a course.
2. Confirm the draft is **not** student-visible before approval.
3. Approve it; confirm it appears to the enrolled students.
**Pass:** ☐ approval gate held; student view matches.

## C. Student / pilot scenarios

### C1 — Training record export (S12/S24)
1. As `student1@aviato.test`, export your own record as PDF and XML.
2. Confirm the PDF opens and the XML parses.
3. Attempt to export another student's record — expect 403.
**Pass:** ☐ own record exports in three formats; others are refused.

### C2 — Certificate verification (S16/S24)
1. Issue/locate a certificate; open its public verify URL.
2. Confirm holder, course, issuer, status — and no scores.
3. With anchoring on: confirm the anchor block reports `hash_matches`.
**Pass:** ☐ verify page is thin, correct, and tamper-evident.

## D. Registrar / coordinator scenarios

### D1 — Bulk enrollment (S22)
1. Import a roster against an offering via import-roster.
2. Confirm the report lists matched enrollments and any
   `no_platform_account` rows by email.
**Pass:** ☐ unmatched emails are reported, never silently dropped.

### D2 — Budget ceiling (S18)
1. Set a small AI budget on a course; generate drafts until it trips.
2. Confirm the 409 refusal names the ceiling and the remediation.
**Pass:** ☐ the ceiling stops spend, not the tenant.

## E. Auditor scenarios

### E1 — Readiness matrix + regulator report (S24)
1. `GET /api/aviation/audit-readiness/` — matrix over all pilots.
2. `POST /api/aviation/reports/regulatory-audit/` for one student, EASA, XML.
3. Confirm the audit trail records both actions.
**Pass:** ☐ matrix + submission + audit trail all correct.

### E2 — Refusal clarity (all sprints)
Spot-check five refusals across the flows above. Each must carry
`code`, `detail`, `remediation`.
**Pass:** ☐ five of five.

---

## Sign-off

| Role | Name | Date | All scenarios passed |
|---|---|---|---|
| Tenant administrator | | | ☐ |
| Instructor | | | ☐ |
| Student representative | | | ☐ |
| Registrar | | | ☐ |
| Auditor | | | ☐ |

Any failed scenario blocks sign-off. Record the failure, fix, re-run the
scenario — not the whole script.
