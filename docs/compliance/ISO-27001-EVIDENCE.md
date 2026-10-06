# ISO 27001 Evidence — LMS Aviation Platform

> **Status: evidence catalogue, not a certificate.** Certification requires an
> accredited external auditor. This document maps the platform's technical
> controls to Annex A control families and names the artefacts an auditor will
> be shown. The audit itself is an **operator action** — schedule it with a
> certification body; the agent program cannot execute it.

## Scope

The platform: Django multi-tenant LMS (flexicash-saas), its API surface
(`/api/...`), background workers (Celery), and the per-tenant Postgres
schemas. Out of scope: the corporate office network and end-user laptops
(covered by the operator's separate ISMS scope statement).

## Control-to-evidence mapping

| Annex A area | Control implemented in the platform | Evidence artefact |
|---|---|---|
| A.5 Policies | Information-security policy signed by management | `docs/compliance/ISO-27001-EVIDENCE.md` + operator-signed policy PDF |
| A.8.2 Privileged access | Staff gates above feature flags; role permission matrix (`core_platform/rbac.py`) | `tests/core_platform/test_rbac.py` results; role matrix export |
| A.8.3 Access restriction | Per-tenant schema isolation; `SERVER_NAME` tenant routing; 403 bodies that name the missing permission | nightly `tests/` gate report (2,075 passed) |
| A.8.9 Configuration mgmt | Migrations reviewed and applied via `migrate_schemas`; flags ship dark (`mcp.server`, sprint-24 trio) | git history; `FeatureFlag` seed audit |
| A.8.12 DLP / data leakage | AI data-handling policy with region pinning + PII redaction (`ai/hardening.py`); invocation log `ai/invocations` | policy rows per tenant; invocation log export |
| A.8.16 Monitoring | AuditEvent trail (all sprints write `AuditLogger` entries); AI incidents; provider health panel | audit-event export; `/api/ai/provider-health/` |
| A.8.24 Crypto | AES-256-GCM envelope encryption for AI keys (`ai/crypto.py`); keys never serialized; fingerprints only | `tests/ai/test_sprint23_providers.py` (encryption round-trip, duplicate refusal) |
| A.8.25 Secure dev lifecycle | Nightly regression gate `nightly-tests.sh`; code review on every merge | gate logs; PR history |
| A.8.28 Secure coding | Loud-refusal convention (403 names the vendor, 400 lists capabilities, 502 adapter_missing); idempotent ingest | sprint test suites 21–24 |
| A.8.32 Change mgmt | Sprint commits with intent messages; TEST_FINDINGS.md gate history | git log; TEST_FINDINGS.md |

## Statement of applicability gaps (declare to the auditor)

1. **ISO 27001 certification** — not yet executed. Operator action: engage an
   accredited certification body; this catalogue is the input to Stage 1.
2. **Physical security controls** — hosted infrastructure; evidence comes
   from the cloud provider's own ISO 27001/SOC 2 reports. Attach them.
3. **Supplier security (A.5.19-23)** — vendor list exists (connectors app:
   Monday.com, Banner, Workday…); supplier review records are operator
   paperwork to be produced.

## Evidence refresh cadence

- Nightly gate log: retained 90 days.
- Audit-event export: quarterly, signed by the security officer.
- Key-rotation records (`ai/keys_models.KeyRotationEvent`): retained
  indefinitely, one row per rotation with its zero-failed-requests gate.
