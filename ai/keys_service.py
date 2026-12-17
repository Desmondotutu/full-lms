"""
Sprint 23 service: multi-key load balancing, zero-downtime rotation.

``pick_key`` is what a backend calls instead of reading
``ProviderConfig.api_key`` directly: keys are tried in priority order,
round-robin within a priority, and an exhausted key (a 401/429 from the
vendor) is skipped without a config change. ``rotate`` retires one key
and promotes another in the same transaction — the in-flight requests
keep the old key until they finish, which is what makes the rotation
zero-downtime rather than merely fast.
"""

import logging

from django.db import transaction
from django.utils import timezone

from .crypto import decrypt_value, encrypt_value, key_fingerprint
from .keys_models import KeyRotationEvent, ProviderHealthCheck, ProviderKey

logger = logging.getLogger(__name__)

#: Round-robin counter, per provider. Process-local by design: with two
#: workers the balance is approximate, which is fine — the point is that
#: no single key carries every request, not that counts are equal.
_RR: dict[str, int] = {}


def add_key(
    *, provider: str, plaintext: str, label: str = "", priority: int = 1, actor=None
) -> ProviderKey:
    """Register a key. Duplicate fingerprints are refused, not merged."""
    fingerprint = key_fingerprint(plaintext)
    if ProviderKey.objects.filter(provider=provider, fingerprint=fingerprint).exists():
        raise ValueError("This key is already registered for the provider.")
    return ProviderKey.objects.create(
        provider=provider,
        label=label,
        _ciphertext=encrypt_value(plaintext),
        fingerprint=fingerprint,
        priority=priority,
        created_by=actor,
    )


def pick_key(provider: str) -> ProviderKey:
    """The key for the next request. Raises KeyError when none is active."""
    keys = list(
        ProviderKey.objects.filter(
            provider=provider, status=ProviderKey.Status.ACTIVE, priority__gt=0
        ).order_by("priority", "id")
    )
    if not keys:
        raise KeyError(f"No active key for provider '{provider}'.")
    top_priority = keys[0].priority
    pool = [k for k in keys if k.priority == top_priority]
    if len(pool) == 1:
        return pool[0]
    index = _RR.get(provider, 0) % len(pool)
    _RR[provider] = index + 1
    return pool[index]


def plaintext_for(key: ProviderKey) -> str:
    return decrypt_value(bytes(key._ciphertext))


def mark_exhausted(key: ProviderKey) -> None:
    """A 401/429'd key sits out (priority 0) instead of being deleted —
    the audit trail keeps it, and an operator can restore it."""
    key.priority = 0
    key.save(update_fields=["priority"])


@transaction.atomic
def rotate(
    *, provider: str, new_plaintext: str, trigger: str = "scheduled", actor=None
) -> tuple[ProviderKey, KeyRotationEvent]:
    """Zero-downtime rotation: add the new key, retire the old, record it."""
    new_key = add_key(provider=provider, plaintext=new_plaintext, priority=1, actor=actor)
    old_keys = ProviderKey.objects.filter(
        provider=provider, status=ProviderKey.Status.ACTIVE
    ).exclude(pk=new_key.pk)
    start = timezone.now()
    failed = _probe_failed_requests(provider)
    for old in old_keys:
        old.status = ProviderKey.Status.RETIRED
        old.rotated_at = start
        old.save(update_fields=["status", "rotated_at"])
    event = KeyRotationEvent.objects.create(
        provider=provider,
        new_key=new_key,
        old_key=old_keys.first(),
        trigger=trigger,
        failed_requests=failed,
        performed_by=actor,
    )
    return new_key, event


def _probe_failed_requests(provider: str) -> int:
    """Failed requests in the last five minutes, from the usage log."""
    import datetime

    from .ops_models import AIIncident

    since = timezone.now() - datetime.timedelta(minutes=5)
    return AIIncident.objects.filter(provider=provider, created_at__gte=since).count()


def record_health(
    provider: str, *, ok: bool, latency_ms: int = 0, error: str = ""
) -> ProviderHealthCheck:
    return ProviderHealthCheck.objects.create(
        provider=provider, ok=ok, latency_ms=latency_ms, error=error[:255]
    )


def health_snapshot() -> dict:
    """Per-provider latest health + rolling 24h error rate, for the ops
    dashboard's live cost/health panel."""
    import datetime

    since = timezone.now() - datetime.timedelta(hours=24)
    providers = sorted(
        set(
            ProviderHealthCheck.objects.filter(checked_at__gte=since).values_list(
                "provider", flat=True
            )
        )
    )
    out = {}
    for provider in providers:
        checks = ProviderHealthCheck.objects.filter(provider=provider, checked_at__gte=since)
        # Probes written in the same transaction share ``checked_at``; the
        # ``-id`` tiebreaker keeps "latest" deterministic.
        latest = checks.order_by("-checked_at", "-id").first()
        total = checks.count()
        failures = checks.filter(ok=False).count()
        out[provider] = {
            "latest_ok": latest.ok if latest else None,
            "latest_latency_ms": latest.latency_ms if latest else None,
            "checks_24h": total,
            "error_rate_pct": round(100 * failures / total, 1) if total else 0.0,
        }
    return out
