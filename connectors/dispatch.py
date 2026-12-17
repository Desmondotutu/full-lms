"""
Phase 5 P0 — outbound webhook dispatch engine.

The engine turns catalogue events (§4.7 event catalog) into signed HTTP
deliveries:

* ``emit()`` — publish one event to every active subscription, recording
  a delivery row per subscription and attempting it immediately;
* retry/backoff — failed deliveries are re-attempted with exponential
  backoff by ``retry_due_deliveries()`` (the beat task's payload);
* dead-letter queue — a delivery that exhausts ``max_attempts`` is parked
  as ``dead_letter`` for inspection and manual replay, never dropped;
* HMAC-SHA256 signature — every request carries ``X-Aviato-Signature``
  computed over the body with the subscription's secret, so the receiver
  can verify the sender.

Delivery is idempotent per (subscription, event_id): re-emitting the
same event id changes nothing, which is how an at-least-once retry loop
never creates duplicates on the other end.

The transport seam follows the adapter convention: tests swap
``set_transport``; the default in the shared/test schema is a
deterministic local fake so the suite never makes a real network call.
The live HTTP path is wired the same way — same ``(url, body, signature)``
contract, same signed envelope — so signing is end-to-end tested and a
live run just swaps that one seam. The HTTP transport is enabled by
:class:`WebhookSubscription.live_transport`; until a subscription opts in
the engine keeps using the local fake so nothing in this repo starts
calling out during development or CI.
"""

import contextlib
import hashlib
import hmac
import json
import logging
import uuid
from datetime import timedelta

import httpx
from django.utils import timezone

from .models import OutboundWebhookDelivery, WebhookSubscription

logger = logging.getLogger(__name__)


class _LiveTransportContext:
    """A context manager that enables the live HTTP transport for one test.

    Usage::

        with dispatch._LiveTransportContext(subscription_pk=sub.pk):
            dispatch.emit(...)

    On exit the per-subscription guard and any previously injected
    transport are both restored, so a failure inside the block cannot
    leave the shared schema pointed at a real address.
    """

    def __init__(self, *, subscription_pk: int | None = None):
        self._subscription_pk = subscription_pk
        self._previous_transport = None
        self._previous_live_active = None
        self._previous_live_subscription = None

    def __enter__(self):
        global _TRANSPORT
        self._previous_transport = _TRANSPORT
        self._previous_live_active = _LIVE_CONTEXT_ACTIVE
        self._previous_live_subscription = _LIVE_CONTEXT_SUBSCRIPTION
        _TRANSPORT = None
        set_transport_context(subscription_pk=self._subscription_pk)
        return self

    def __exit__(self, *exc):
        global _TRANSPORT, _LIVE_CONTEXT_ACTIVE, _LIVE_CONTEXT_SUBSCRIPTION
        _TRANSPORT = self._previous_transport
        _LIVE_CONTEXT_ACTIVE = self._previous_live_active
        _LIVE_CONTEXT_SUBSCRIPTION = self._previous_live_subscription


#: Base backoff for retries: attempt n waits backoff_base * 2**(n-1).
BACKOFF_BASE_SECONDS = 60
MAX_ATTEMPTS = 5

# ── transport seam ──────────────────────────────────────────────────────────

_TRANSPORT = None


def set_transport(fn) -> None:
    """Swap the HTTP transport; ``None`` restores the local fake.

    The injected function receives ``(url, body_bytes, signature)`` and
    returns a dict with ``status_code`` and optional ``error``. Tests use
    it to simulate 5xx, timeouts, and success without a socket.
    """
    global _TRANSPORT
    _TRANSPORT = fn


#: Thread-local guard so the live-HTTP tests can enable the real transport
#: for one httpx/WSGI in-process server without letting the shared schema leak
#: anywhere else. Outside of a ``set_transport_context`` block the engine
#: still routes live subscribers through the local fake.
_LIVE_CONTEXT_ACTIVE = False
_LIVE_CONTEXT_SUBSCRIPTION = None


def set_transport_context(*, subscription_pk: int | None = None) -> None:
    """Enable the live HTTP transport for the duration of a ``with`` block.

    Use only in tests that stand up their own httpx/WSGI server. The
    context manager restores both the per-subscription guard and the
    injected transport on exit, so a failure inside the block cannot
    leave the shared schema pointing at a real address.
    """
    global _LIVE_CONTEXT_ACTIVE, _LIVE_CONTEXT_SUBSCRIPTION
    _LIVE_CONTEXT_ACTIVE = True
    _LIVE_CONTEXT_SUBSCRIPTION = subscription_pk


def _should_use_live_transport(subscription: WebhookSubscription) -> bool:
    """True only when a live context is active for this exact subscriber."""
    if not _LIVE_CONTEXT_ACTIVE:
        return False
    if _LIVE_CONTEXT_SUBSCRIPTION is not None:
        return subscription.pk == _LIVE_CONTEXT_SUBSCRIPTION
    return False


def _local_transport(url: str, body: bytes, signature: str) -> dict:
    """Deterministic fake: every delivery 'succeeds' with 200."""
    return {"status_code": 200}


def _http_transport(
    subscription: WebhookSubscription,
    url: str,
    body: bytes,
    signature: str,
    *,
    timeout: float = 15.0,
) -> dict:
    """Live HTTP transport.

    Sends the signed canonical envelope to the subscriber with
    ``X-Aviato-Signature``; the subscriber verifies with the shared
    secret and the exact body bytes we sent. Returns the shape the
    delivery path already expects — ``{"status_code": ..., "error": ...}``.
    """
    headers = {
        "Content-Type": "application/json",
        "X-Aviato-Signature": signature,
    }
    headers.update(subscription.auth_headers())
    client: httpx.Client | None = None
    try:
        client = httpx.Client(timeout=timeout)
        try:
            resp = client.post(url, content=body, headers=headers)
        except httpx.TimeoutException as exc:
            return {"status_code": 0, "error": f"timeout: {exc}"}
        except httpx.RequestError as exc:
            return {"status_code": 0, "error": f"request_error: {exc}"}
        status_code = int(getattr(resp, "status_code", 0) or 0)
        error = ""
        if not (200 <= status_code < 300):
            body_snippet = ""
            try:
                body_snippet = resp.text[:200]
            except Exception:
                body_snippet = "(unreadable)"
            error = f"upstream {status_code}: {body_snippet}"
        return {"status_code": status_code, "error": error}
    finally:
        if client is not None:
            with contextlib.suppress(Exception):
                client.close()


def _transport(subscription: WebhookSubscription):
    """
    Pick the transport for one delivery.

    - An explicitly injected transport (tests) always wins.
    - Otherwise, a subscriber that has opted into live delivery uses the
      HTTP transport; everyone else keeps the local fake so the shared
      test schema never makes a real network call.
    """
    if _TRANSPORT is not None:
        return _TRANSPORT
    # The per-subscriber flag is the production opt-in; the test context
    # (set_transport_context) is an even tighter override that only trusts
    # one httpx server at a time — used by the live-HTTP tests below.
    if _should_use_live_transport(subscription):
        return lambda url, body, signature: _http_transport(subscription, url, body, signature)
    if subscription.live_transport:
        return lambda url, body, signature: _http_transport(subscription, url, body, signature)
    return _local_transport


# ── signing ─────────────────────────────────────────────────────────────────


def sign_payload(secret_key: str, body: bytes) -> str:
    """HMAC-SHA256 of the exact body bytes we send."""
    return hmac.new(secret_key.encode("utf-8"), body, hashlib.sha256).hexdigest()


def build_body(event_key: str, event_id: str, payload: dict) -> bytes:
    """Canonical JSON body. ``sort_keys`` keeps the signature stable."""
    envelope = {
        "event": event_key,
        "event_id": event_id,
        "timestamp": timezone.now().isoformat(),
        "data": payload,
    }
    return json.dumps(envelope, sort_keys=True, separators=(",", ":")).encode()


# ── delivery ────────────────────────────────────────────────────────────────


def _attempt(delivery: OutboundWebhookDelivery) -> None:
    """Deliver once, recording the outcome and scheduling retry/dead-letter."""
    subscription = delivery.subscription
    body = build_body(delivery.event_key, delivery.event_id, delivery.payload)
    signature = sign_payload(subscription.secret_key, body)
    delivery.attempt += 1
    delivery.last_attempt_at = timezone.now()
    delivery.request_signature = signature

    try:
        result = _transport(subscription)(subscription.url, body, signature)
        status_code = int(result.get("status_code") or 0)
        delivery.last_status_code = status_code
        delivery.last_error = result.get("error", "")
    except Exception as exc:  # noqa: BLE001 — transport failures are data
        status_code = 0
        delivery.last_status_code = None
        delivery.last_error = f"{type(exc).__name__}: {exc}"

    if 200 <= status_code < 300:
        delivery.status = OutboundWebhookDelivery.Status.DELIVERED
        delivery.next_attempt_at = None
        delivery.delivered_at = timezone.now()
        logger.info("webhook delivered %s → %s (200)", delivery.event_key, subscription.url)
    else:
        backoff = BACKOFF_BASE_SECONDS * (2 ** (delivery.attempt - 1))
        if delivery.attempt >= (delivery.max_attempts or MAX_ATTEMPTS):
            delivery.status = OutboundWebhookDelivery.Status.DEAD_LETTER
            delivery.next_attempt_at = None
            logger.warning(
                "webhook dead-lettered %s → %s after %s attempts: %s",
                delivery.event_key,
                subscription.url,
                delivery.attempt,
                delivery.last_error or status_code,
            )
        else:
            delivery.status = OutboundWebhookDelivery.Status.FAILED
            delivery.next_attempt_at = timezone.now() + timedelta(seconds=backoff)
    delivery.save(
        update_fields=[
            "attempt",
            "last_attempt_at",
            "request_signature",
            "last_status_code",
            "last_error",
            "status",
            "next_attempt_at",
            "delivered_at",
        ]
    )


# ── public API ──────────────────────────────────────────────────────────────


def emit(event_key: str, payload: dict, *, event_id: str | None = None) -> dict:
    """Publish an event to every active subscription.

    Returns a summary; per-subscription outcomes live on the delivery
    rows. Re-emitting the same ``event_id`` is a no-op for already-created
    deliveries — idempotency at the emitter, not just the receiver.
    """
    event_id = event_id or uuid.uuid4().hex
    deliveries = []
    for subscription in WebhookSubscription.objects.filter(event_key=event_key, is_active=True):
        delivery, created = OutboundWebhookDelivery.objects.get_or_create(
            subscription=subscription,
            event_id=event_id,
            defaults={"event_key": event_key, "payload": payload},
        )
        if created:
            _attempt(delivery)
        deliveries.append(
            {
                "id": delivery.pk,
                "status": delivery.status,
                "created": created,
            }
        )
    # Workflow engine (T-WF-02/03): best-effort, secondary, never load-bearing.
    # A rule evaluation failure must not affect the webhook deliveries above.
    try:
        from workflow_engine.engine import dispatch_safe as _wf_dispatch

        _wf_dispatch(event_key, payload, event_id=event_id)
    except Exception:
        logger.debug("workflow dispatch skipped for %s", event_key, exc_info=True)
    return {
        "event_key": event_key,
        "event_id": event_id,
        "subscribers": len(deliveries),
        "deliveries": deliveries,
    }


def retry_due_deliveries(*, chunk: int = 200) -> dict:
    """Re-attempt every failed delivery whose backoff is due.

    This is the beat task's payload (``connectors/tasks.py``). Only
    ``failed`` rows are re-driven here; dead letters need a human's
    ``replay_delivery``.
    """
    due = OutboundWebhookDelivery.objects.filter(
        status=OutboundWebhookDelivery.Status.FAILED, next_attempt_at__lte=timezone.now()
    )[:chunk]
    attempted = 0
    for delivery in due:
        _attempt(delivery)
        attempted += 1
    return {"attempted": attempted}


def replay_delivery(delivery_id: int) -> dict:
    """Manually re-drive one delivery (dead-letter rescue or retry)."""
    delivery = OutboundWebhookDelivery.objects.select_related("subscription").get(pk=delivery_id)
    delivery.status = OutboundWebhookDelivery.Status.PENDING
    delivery.attempt = 0
    delivery.next_attempt_at = None
    delivery.save(update_fields=["status", "attempt", "next_attempt_at"])
    _attempt(delivery)
    return {
        "id": delivery.pk,
        "event_key": delivery.event_key,
        "status": delivery.status,
        "last_status_code": delivery.last_status_code,
        "last_error": delivery.last_error,
    }
