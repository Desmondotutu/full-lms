# Penetration-Test Plan — LMS Aviation Platform

> **Status: plan and scope, not a test report.** An external, human-led
> penetration test is an **operator action** — contract a CREST/OSSTMM-
> recognised firm, give them a staging tenant, and let them attack. This
> document is the brief they receive, and the checklist the agent program
> has already automated the boring half of.

## Engagement scope

**In scope (staging tenant `test.localhost` only):**
- All `/api/` endpoints (DRF) — authentication, tenant isolation, RBAC.
- The MCP server (`/api/mcp/`) — tool permission scoping, approval flow.
- The connectors webhook endpoints (`/api/connectors/*/webhook/`) —
  replay, forging, idempotency abuse.
- The public certificate-verify endpoint (`/api/certificates/verify/<code>`)
  — enumeration, information leakage.
- Offline flight-log sync (`/api/aviation/flight-log/sync/`) — batch abuse,
  cross-student writes.
- Regulatory audit exports — authorisation on the POST form path.

**Out of scope:** production tenant data, live AI vendor accounts, DoS
beyond a staging instance, social engineering.

## Automated coverage already in the gate

| Attack class | Automated check | Where |
|---|---|---|
| Broken access control (student → staff views) | 403 assertions per view | suites 18, 21, 23 |
| Tenant cross-schema reads | `SERVER_NAME` mismatch → 404 | tests/conftest pattern |
| IDOR on exports | own-record-only + `audit.export` gate | `tests/aviation/` |
| MCP tool smuggling | `_require_params` refuses extra args | `tests/mcp/test_mcp_server.py` |
| MCP approval bypass | decision requires `tenant.manage` AND tool permission | `tests/mcp/test_mcp_server.py` |
| Webhook replay | unique connector+delivery_id | `tests/connectors/test_connectors.py` |
| Key leakage | ciphertext-at-rest, fingerprints only | `tests/ai/test_sprint23_providers.py` |
| Rate-limit evasion | `check_rate_limit` per key | MCP server suite |
| PII exfiltration via AI | region pinning + redaction refusal | `tests/api/test_ai_governance.py` |

## Manual test plan (external firm)

1. **Authentication**: session fixation, brute-force on `/api/token/`,
   OTP flows, password-reset token entropy.
2. **Tenant isolation**: attempt cross-tenant reads with forged Host
   headers; subdomain takeover patterns on `*.localhost` routing.
3. **Injection**: ORM-backed inputs, JSON field path abuse
   (`requirements` filters), XML import on audit packages.
4. **File handling**: PDF/XML export rendering with hostile metadata
   (XXE on the XML package, PDF font attacks).
5. **Business logic**: certificate lifecycle bypass (approve before
   verify), budget ceiling races, rotation-window key reuse.
6. **Webhooks**: signature forging, delivery_id collision, timing attacks.

## Deliverables and remediation

- Findings ranked CVSS ≥ 7 must be fixed within 30 days; the fix lands
  with a regression test in the nightly gate (pattern: every sprint's
  refusal tests).
- Retest window: 14 days after remediation.
- Report archived with the ISO evidence catalogue (`ISO-27001-EVIDENCE.md`).
