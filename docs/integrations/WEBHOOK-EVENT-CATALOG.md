# Outbound Webhook Event Catalog

The platform's outbound webhook contract. Registered in code
(`connectors/services.py :: OUTBOUND_EVENTS`) and mirrored into the
`WebhookEventDefinition` table so the admin can see what exists without
reading source.

> **Honest status (Sprint 25):** the catalog below is the *contract* — the
> event keys, versions and payload shapes subscribers should build against.
> Subscription management, signed delivery and dispatch retries are the
> documented next hardening step; today the platform registers the catalog
> and ingests inbound deliveries. Do not promise a subscriber live delivery
> until that step lands. The inbound side, by contrast, is live and
> idempotent today.

**Versioning contract: fields added, never removed.** Each event carries an
integer `schema_version`. A subscriber reads what it knows and ignores what
it does not. A breaking change — renaming or removing a field — requires a
new version number, a deprecation window, and a line in this document.

## Inbound, for completeness

`POST /api/connectors/{system}/webhook/` accepts any vendor's delivery:

| Header/field | Meaning |
|---|---|
| `X-Delivery-Id` (or body `delivery_id`) | The idempotency key. Replays with the same id are acknowledged as duplicates, not reprocessed. |
| body `event_type` | Free-form label, stored verbatim (`unknown` when absent). |
| body | Stored as the payload. |

The ingest is idempotent on `connector + delivery_id` — that layer is
enforced regardless of transport. **Signature verification is not yet
enforced**; it belongs with the live-credential transport (see
[MONDAY-INTEGRATION.md](MONDAY-INTEGRATION.md) §4). Do not point the public
webhook at anything more sensitive than catalog data until it ships.

## The events (schema_version 1)

The payload shapes below are the **published contract** for the dispatch
work; they are the shapes the emitters must produce when delivery lands.

### `enrollment.created`
A student was enrolled in a course offering.

```json
{
  "event_type": "enrollment.created",
  "schema_version": 1,
  "student_email": "pilot@flight-school.test",
  "course_code": "PPL-101",
  "offering_id": 1042
}
```

### `enrollment.dropped`
A student dropped a course offering. Same shape as `enrollment.created`.

### `certificate.issued`
A certificate was issued to a student.

```json
{
  "event_type": "certificate.issued",
  "schema_version": 1,
  "certificate_number": "AV-2026-000123",
  "student_email": "pilot@flight-school.test",
  "course_code": "PPL-101",
  "verification_code": "verify at /api/certificates/verify/{code}"
}
```

### `grade.published`
A final grade was published for a student.

```json
{
  "event_type": "grade.published",
  "schema_version": 1,
  "student_email": "pilot@flight-school.test",
  "course_code": "PPL-101",
  "grade": "pass"
}
```

### `session.scheduled`
A classroom or simulator session was booked.

```json
{
  "event_type": "session.scheduled",
  "schema_version": 1,
  "session_kind": "classroom|simulator",
  "room_or_sim": "SIM-2",
  "starts_at": "2026-10-12T09:00:00+00:00",
  "ends_at": "2026-10-12T11:00:00+00:00"
}
```

## Subscriber checklist

- [ ] Treat `duplicate: true` responses as success — the platform already
      processed that delivery.
- [ ] Never rely on ordering; events are independent records.
- [ ] Reconcile with the platform ids (`offering_id`, `certificate_number`),
      not with timestamps.
- [ ] Register exactly one `X-Delivery-Id` per logical delivery and retry
      with the **same** id after a failure.
