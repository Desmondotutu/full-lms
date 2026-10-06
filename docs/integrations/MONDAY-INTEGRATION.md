# Monday.com Integration Guide

What the platform does with Monday.com today, what it deliberately does **not**
do yet, and how to take it live. Read the caveat in §4 before promising a
date to a customer.

## 1. What exists (Sprint 22)

The connectors app (`connectors/`) treats Monday.com as one external system
among a catalog (`ExternalConnector.System.MONDAY`), with:

- **Outbound sync** of the platform's vocabulary into Monday items —
  courses, offerings, enrollments, certificates, tasks — normalised into
  `Change` rows (`connectors/framework.py`) and applied by
  `services.apply_sync`, which returns a reconciliation report
  (`applied / skipped / errors`, each with a reason — no silent drops).
- **Inbound webhooks** at `POST /api/connectors/monday/webhook/`,
  acknowledged idempotently on `X-Delivery-Id`.
- **Sync mappings** (`SyncMapping`) binding an external item to a platform
  entity, and a unified-dashboard store (`SyncedExternalItem`) so the UI can
  show what came from where without a live call.

## 2. How to connect a tenant

```
POST /api/connectors/          # register: system=monday, display_name=…
POST /api/connectors/{id}/sync/?direction=outbound&entity=course
POST /api/connectors/{id}/import-roster/   # SIS path, email-matched
```

Every call answers with the reconciliation report. `errors` rows name the
reason (unknown mapping, capability unsupported, authorisation missing) —
the report is the operator's worklist, not a log line.

## 3. Taking it live — the transport seam

The adapter **never** calls Monday.com directly from its body. It goes
through the per-system transport seam:

```python
from connectors.adapters import set_transport, _local_monday

def real_monday(method: str, url: str, **kwargs):
    # your HTTP client + API token, retries, backoff
    ...

set_transport(real_monday, system="monday")
```

Until a real transport is configured, the platform ships a deterministic
local fake (`_local_monday`: a 3-item board with stable ids) so tests, demos
and the mapping workshop have something honest to look at. That seam is the
**entire** difference between the demo and production — the adapter, the
mappings, the reconciliation and the audit trail are identical.

## 4. Caveats — read before selling this

1. **The mapping workshop entry criterion was not held.** Sprint 22 shipped
   without a real Monday board to walk the field mappings against. The
   mapping defaults are platform-reasonable, not customer-verified. Before
   go-live: run the workshop with the customer's actual board, record the
   agreed field map per entity, and encode it in `SyncMapping` rows.
2. **Live credentials are untested.** The live transport is the documented
   next hardening step: real API token handling, rate-limit respect
   (Monday's mutation budget), signature verification on inbound webhooks
   (the storage-idempotency layer is enforced regardless), and pagination
   for boards beyond the demo size.
3. **The roster import is email-matched by design.** Unmatched rows are
   reported (`no_platform_account`), never auto-created — deciding to
   create an account is a human's call.

## 5. Operational checklist

- [ ] `ExternalConnector` row created, display name meaningful
- [ ] Mapping workshop held; field maps recorded per entity
- [ ] Live transport configured and smoke-tested against a sandbox board
- [ ] Webhook endpoint registered in the Monday app with `X-Delivery-Id` set
- [ ] Reconciliation report reviewed after the first two syncs — expect
      skips on the first run; investigate any *error*
- [ ] Audit trail spot-checked (`audit_events` for the connector actions)
