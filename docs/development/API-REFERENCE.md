# API Reference — Where It Lives and How to Read It

The machine-readable reference is generated, not hand-maintained. drf-spectacular
introspects every DRF view and serializer in the codebase, so **the schema is a
build artefact of the code** — if an endpoint is not in the schema, it does not
exist.

## The three surfaces

| Surface | URL | What it is |
|---|---|---|
| OpenAPI 3 schema | `GET /api/schema/` | The generated document (YAML). Feed it to codegen or Postman. |
| Swagger UI | `GET /api/docs/` | Browsable reference with "try it" — authenticated with your session. |
| This document | `docs/development/API-REFERENCE.md` | The map: what the big areas are and the conventions the schema cannot tell you. |

## Conventions every endpoint shares

### Tenancy is the Host header

django-tenants resolves the schema from the request host: `test.localhost`
routes to the test tenant's schema. An unmatched host is a **404 before any
view runs** — there is no cross-tenant data to leak, and a client pointed at
the wrong host sees missing routes, not someone else's data.

### The refusal envelope

Every refusal body carries the same three fields (established Sprint 16):

```json
{
  "code": "budget_ceiling",
  "detail": "Course budget of $50.00 is exhausted.",
  "remediation": {"action": "raise_budget", "current_usd": "50.00"}
}
```

`code` is for the client's switch statement, `detail` is for a human,
`remediation` names the action that could succeed. Status codes are
semantic: **403** the actor, **404** the thing is not there or is not yours,
**409** the state refused it, **502** the upstream integration is missing
(`adapter_missing`), **503** every provider is down.

### Permission gates sit above feature flags

A capability flag (`FeatureFlag`, e.g. `mcp.server`, the Sprint 24 trio) can
only ever *narrow* access below the RBAC check — a flag never grants a
permission the role does not hold. Most new surfaces ship **dark**
(`enabled=False` in the seed) and are switched on per tenant after review.

## Endpoint map (the upgrade program's additions)

| Area | Endpoints | Gate |
|---|---|---|
| AI provider registry + flags | `/api/ai-providers/`, `/api/feature-flags/` | staff + `tenant.manage` to write |
| AI governance | `/api/ai/data-policy/`, `/api/ai/provider-residency/`, `/api/ai/preflight/`, `/api/ai/invocations/` | staff |
| AI operations (S18) | `/api/ai/feature-routes/`, `/api/ai/budgets/`, `/api/ai/budget-alerts/`, `/api/ai/incidents/`, `/api/ai/drafts/`, `/api/ai/tutor/…`, `/api/ai/design/course/`, `/api/ai/generate/assessment/`, `/api/ai/model-options/`, `/api/ai/content/` | role-scoped per view |
| Multi-provider AI (S23) | `GET /api/ai/provider-health/` | staffish (admin, auditor, coordinator, instructor, registrar) |
| MCP server (S21) | `POST /api/mcp/` (JSON-RPC 2.0: `initialize`, `tools/list`, `tools/call`, `ping`), `/api/mcp/approvals/`, `/api/mcp/approvals/{id}/decide/` | staff above the `mcp.server` flag; decision needs `tenant.manage` + the tool's permission |
| Connectors (S22) | `/api/connectors/`, `/api/connectors/{id}/sync/`, `/api/connectors/{id}/import-roster/`, `/api/connectors/{system}/webhook/` | sync/import: staff; webhook: public, idempotent |
| Audit exports (S12/S24) | `GET+POST /api/aviation/training-records/{id}/export/`, `POST /api/aviation/reports/regulatory-audit/` | own record; others need `audit.export` |
| Certificates (S16/S24) | `/api/aviation/certificate-…`, public `GET /api/certificates/verify/{code}` | lifecycle roles; verify is public |
| Offline sync (S24) | `POST /api/aviation/flight-log/sync/` | authenticated; own log (instructors may sync for named students) |
| Regulatory catalogue | `GET /api/aviation/audit/authorities/`, `GET /api/aviation/audit-readiness/` | readiness matrix: `audit.export`/`audit.view` |

## Client checklist

1. Point the client at the **tenant host**, never the bare server name.
2. Read refusals by `code`; render `remediation` where you can act on it.
3. Treat `503` as back-off, `409` as "do something different".
4. Webhook consumers: send `X-Delivery-Id` — replays with the same id are
   acknowledged, not reprocessed.
5. Offline capture devices: generate a stable `client_uuid` per capture;
   the sync endpoint is idempotent on it forever.
