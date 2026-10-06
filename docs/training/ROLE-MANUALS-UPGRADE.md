# Role Manuals — What the Upgrade Gives You

Per-role guide to the capabilities the unification program added. The base
system is covered by the existing guides in this directory
([student-guide.md](student-guide.md), [instructor-guide.md](instructor-guide.md),
[platform-administrator-guide.md](platform-administrator-guide.md)); this
document is only the delta, organised by role.

---

## Tenant administrator

**What you can now decide, and where.**

- **Feature flags** (`FeatureFlag` via `/api/feature-flags/`): every new
  capability ships dark. The flags you will be asked about:
  - `mcp.server` — the agent/MCP door (Phase 4 Sprint 21). Off means an
    agent cannot do anything, on means staff users may call the eight
    read-mostly tools; *mutations* still require a named human approval.
  - `reports.regulatory_audit`, `certificates.anchoring`,
    `flightrecords.offline_sync` — the Sprint 24 trio.
- **AI providers** (`/api/ai-providers/`, Sprint 23): bring your own keys
  for OpenAI, Anthropic, Azure OpenAI, AWS Bedrock, Google Gemini,
  Mistral, Meta Llama, Cohere, or any OpenAI-compatible endpoint. Keys are
  encrypted at rest; several keys per provider load-balance by priority;
  an exhausted key sits out instead of erroring. Watch
  `GET /api/ai/provider-health/` for latency and error rates.
- **AI key rotation** (`rotate`): zero-downtime — the new key is added and
  the old retired in one transaction; the rotation event records whether
  any request failed in the window (the gate is zero).
- **Data policy** (`/api/ai/data-policy/`): region pinning, self-hosted
  only, PII redaction, zero retention. This policy applies to *every* AI
  call, whichever feature made it, and a policy-forbidden call is refused
  before anything is sent.
- **Connectors** (`/api/connectors/`): register Monday.com and the SIS
  systems, run syncs, read reconciliation reports. See
  [MONDAY-INTEGRATION.md](../integrations/MONDAY-INTEGRATION.md) and its
  caveats before promising a customer a date.
- **MCP approvals** (`/api/mcp/approvals/`): when an agent requests a
  mutation, you decide. The decision requires `tenant.manage` plus the
  tool's own permission — the same power, two keys.

## Instructor / chief flight instructor

- **AI content tools** (Sprint 18): course design and assessment generation
  with routing, budgets and the approval desk — a draft is published only
  after a human approves it, and your override always beats the AI's score.
- **Offline flight-record sync** (Sprint 24): capture entries in the
  cockpit, replay them at
  `POST /api/aviation/flight-log/sync/`. Replays are safe — the capture's
  `client_uuid` is its identity forever. The report tells you exactly what
  landed, what was already there, and what was refused and why.
- **Model selection** (`/api/ai/model-options/?feature=…`): an allowlist of
  what may serve a feature, with cost previews — you cannot pick a model the
  engine would refuse.

## Student / pilot

- **Digital flight log** with offline capture (see above; your instructor
  may sync on your behalf).
- **Your training record** is exportable at
  `GET /api/aviation/training-records/{your_id}/export/` — JSON, PDF or
  XML, for any of the eight authorities. You can always export *your own*;
  nobody's else without being an auditor.
- **Certificates**: verify links on certificates are public and safe to
  share; a verifier sees holder, course, issuer and status — never a score.
  When the anchor flag is on, the verify page also proves the certificate
  has not changed since it was issued.

## Registrar / training coordinator

- **Enrollment at scale** with bulk import as a first-class source; the
  enrollment row remembers where it came from.
- **Unified calendar and communications** (Sprint 19): classroom bookings,
  instructor availability, notification preferences.
- **AI operations**: budgets per course or per user (`/api/ai/budgets/`),
  incidents (`/api/ai/incidents/`), routing
  (`/api/ai/feature-routes/`) — which provider serves which feature, in
  what order, with failover.
- **Provider health** (`/api/ai/provider-health/`): 24-hour error rates and
  key status per provider; a "sitting out" key count means the provider is
  serving on fewer keys than it owns.

## Auditor / inspector

- **Readiness matrix** (`GET /api/aviation/audit-readiness/`): who is ready
  for which authority, in one call.
- **Regulator submissions** (`POST /api/aviation/reports/regulatory-audit/`,
  Sprint 24): name the student, the authority and the format — JSON, PDF or
  XML — and hand over the document. Every export is on the audit trail.
- **The audit trail itself**: every sprint writes `audit_events`, including
  system actions (webhook deliveries, anchors) that have no human actor.
- **Certificate verification**: the public endpoint recomputes the content
  hash, so tampering after anchoring is detectable by anyone holding the
  document.

## Everyone

- The refusal envelope (`code` / `detail` / `remediation`) is the same
  everywhere. Read `remediation` — it names the action that could succeed.
- If a feature you expected is missing, it is probably a flag: ask your
  administrator whether it has been enabled for this tenant.
