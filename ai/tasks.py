"""
Celery tasks for the ai app.

Suggested-features 5.1 — Automated AI Provider Vault Health Monitoring:
a daily Beat task health-checks every enabled AI provider credential and
writes a WARNING-severity audit event when a provider stops responding so
admins see it on the Audit Trail panel rather than during a student
evaluation.
"""

import logging

from celery import shared_task

logger = logging.getLogger(__name__)


def _audit_system_event(*, action: str, target_id: str, severity: str, metadata: dict) -> None:
    """Append a system-actor audit event, keeping the tenant hash chain intact.

    AuditLogger.log() expects a real user actor; scheduled probes run without
    one, so this writes the AuditEvent row directly with the same
    compute_event_hash chaining the writer and verifier both use.
    """

    from communications.models import AuditEvent
    from core_platform.audit import compute_event_hash

    last = AuditEvent.objects.order_by("-created_at", "-id").values("event_hash").first()
    previous_hash = last["event_hash"] if last else "genesis"
    fields = {
        "actor_id": None,
        "actor_email": "system@health-probe",
        "actor_role": "system",
        "action": action,
        "target_type": "ai_provider",
        "target_id": str(target_id),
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
        target_type="ai_provider",
        target_id=str(target_id),
        severity=severity,
        metadata=metadata,
        previous_hash=previous_hash,
        event_hash=compute_event_hash(previous_hash, fields),
    )


@shared_task(name="ai.tasks.probe_provider_health")
def probe_provider_health() -> dict:
    """Daily health probe over all enabled AI provider credentials.

    Reuses the same bookkeeping fields the manual
    POST /api/ai-providers/{id}/check/ endpoint writes
    (last_checked_at / last_check_ok / last_check_message) so the admin UI's
    masked health output works unchanged.

    Key-configured enabled providers get a lightweight reachability ping of
    the provider base_url — no Authorization header is attached, so the key
    never leaves the vault even on a misconfigured host.
    """
    import httpx
    from django.utils import timezone

    from ai.models import AIProviderCredential
    from core_platform.audit import AuditEventSeverity

    results = []
    for provider in AIProviderCredential.objects.filter(enabled=True):
        provider.last_checked_at = timezone.now()
        ok = False
        detail = ""
        if not provider.key_configured:
            detail = "Provider enabled but key not configured."
        else:
            try:
                base = (provider.base_url or "").rstrip("/")
                if not base:
                    defaults = {
                        "openai": "https://api.openai.com/v1/models",
                        "anthropic": "https://api.anthropic.com/v1/models",
                    }
                    base = defaults.get(provider.provider_type, "")
                if base:
                    with httpx.Client(timeout=10.0) as client:
                        resp = client.head(base, follow_redirects=True)
                    ok = resp.status_code < 500
                    detail = f"HTTP {resp.status_code} from {base}."
                else:
                    ok = True
                    detail = "Configured (no base_url to probe)."
            except Exception as exc:  # noqa: BLE001 — probe must never raise
                detail = f"Health probe failed: {exc}"

        provider.last_check_ok = ok
        provider.last_check_message = detail[:500]
        provider.save(
            update_fields=[
                "last_checked_at",
                "last_check_ok",
                "last_check_message",
            ]
        )

        if not ok:
            try:
                _audit_system_event(
                    action="ai.provider_health_failed",
                    target_id=provider.id,
                    severity=AuditEventSeverity.WARNING,
                    metadata={"detail": detail[:500], "probe": "scheduled"},
                )
            except Exception:  # noqa: BLE001 — audit failure must not raise
                logger.exception("Failed to audit AI provider health failure")

        results.append(
            {
                "provider_id": provider.id,
                "provider_type": provider.provider_type,
                "ok": ok,
                "detail": detail,
            }
        )

    failed = sum(1 for r in results if not r["ok"])
    logger.info("AI provider health probe: %d checked, %d failed", len(results), failed)
    return {"checked": len(results), "failed": failed, "results": results}
