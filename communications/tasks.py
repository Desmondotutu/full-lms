"""
Communications Celery tasks.

Suggested-features 5.3 — Automated Audit Log Cryptographic Hash Chain
Verification: a nightly Beat task walks this tenant's tamper-evident chain
using the exact algorithm from communications/api/audit_views.py and, on any
breakage, appends a CRITICAL audit event so admins see the alert on the
Audit Trail panel without clicking "Verify integrity".

Beat schedule lives in flexicash/settings.py CELERY_BEAT_SCHEDULE.
"""
import logging

from celery import shared_task

logger = logging.getLogger(__name__)


def verify_audit_chain() -> dict:
    """Walk this tenant's audit chain oldest→newest; return the verify payload.

    Mirrors audit_verify_view: LINKAGE (each previous_hash equals the prior
    row's event_hash, genesis rows carry 'genesis') + PAYLOAD (stored hash
    matches recomputation over AUDIT_HASHED_FIELDS).
    """
    from communications.api.audit_views import _hash_payload
    from communications.models import AuditEvent

    rows = list(AuditEvent.objects.all().order_by("created_at", "id"))
    broken_link, unverified_payload = [], []
    previous_hash = "genesis"
    for row in rows:
        if (row.previous_hash or "genesis") != previous_hash:
            broken_link.append(row.id)
        if row.event_hash != _hash_payload(row):
            unverified_payload.append(row.id)
        previous_hash = row.event_hash

    return {
        "checked": len(rows),
        "valid": not broken_link and not unverified_payload,
        "broken_linkage": broken_link,
        "unverified_payload": unverified_payload,
    }


def _log_chain_result(result: dict) -> None:
    """Append an audit event recording this verification run.

    Valid runs log INFO ('audit.trail_verified', mirroring the manual
    endpoint); tampering logs CRITICAL ('audit.trail_tampered') which the
    AuditTrailPanel severity filter surfaces immediately.

    Runs without a request user, so the event is written directly with the
    same compute_event_hash chaining AuditLogger.log() uses.
    """
    from communications.models import AuditEvent
    from core_platform.audit import AuditEventSeverity, compute_event_hash

    valid = result["valid"]
    action = "audit.trail_tampered" if not valid else "audit.trail_verified"
    severity = (
        AuditEventSeverity.CRITICAL if not valid else AuditEventSeverity.INFO
    )

    last = AuditEvent.objects.order_by("-created_at", "-id").values("event_hash").first()
    previous_hash = last["event_hash"] if last else "genesis"
    metadata = {
        "probe": "scheduled",
        "checked": result["checked"],
        "broken_linkage": result["broken_linkage"][:20],
        "unverified_payload": result["unverified_payload"][:20],
    }
    fields = {
        "actor_id": None,
        "actor_email": "system@chain-verify",
        "actor_role": "system",
        "action": action,
        "target_type": "audit_chain",
        "target_id": "scheduled",
        "severity": severity,
        "before_state": {},
        "after_state": {},
        "metadata": metadata,
        "request_id": "",
        "ip_address": "",
        "previous_hash": previous_hash,
    }
    AuditEvent.objects.create(
        actor_email=fields["actor_email"],
        actor_role=fields["actor_role"],
        action=action,
        target_type=fields["target_type"],
        target_id=fields["target_id"],
        severity=severity,
        metadata=metadata,
        previous_hash=previous_hash,
        event_hash=compute_event_hash(previous_hash, fields),
    )


@shared_task(name="communications.tasks.verify_audit_chain_nightly")
def verify_audit_chain_nightly() -> dict:
    """Beat task: nightly tamper-evidence walk + admin-visible verdict."""
    result = verify_audit_chain()
    _log_chain_result(result)
    if not result["valid"]:
        logger.critical(
            "AUDIT CHAIN TAMPERING DETECTED: broken_linkage=%s unverified_payload=%s",
            result["broken_linkage"], result["unverified_payload"],
        )
    return result