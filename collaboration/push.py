"""
Push channel (Phase 4 Sprint 19, task 4).

Mobile is Sprint 24, so there is no APNs/FCM sender yet; web push gained a
real sender in P1 item 12 (``drain_push_queue``, VAPID via pywebpush). What
landed first is the part that makes a push *preference* real instead of
aspirational: the device registry, and a durable queue row per delivery.

That distinction is the whole argument for doing it this sprint. With a queue,
"push is switched off" is verifiable today — the dispatcher is consulted, no
``PushDelivery`` row appears, and the test asserts it. With a stub that logs,
the preference is untestable until Sprint 24 discovers that the dispatcher
never called it.
"""

from __future__ import annotations

import logging
from typing import Iterable

from django.utils import timezone

from collaboration.models import PushDelivery, PushDevice

logger = logging.getLogger(__name__)


def register_device(*, user, token: str, platform: str,
                    app_version: str = "") -> PushDevice:
    """
    Register (or re-register) a device for ``user``.

    Re-registering an existing token reactivates it rather than raising:
    a phone that was temporarily signed out and back in is the same device,
    and the natural response is "welcome back", not a 400 the client cannot
    do anything about.
    """
    platform = (platform or "").lower()
    valid = {choice for choice, _ in PushDevice.Platform.choices}
    if platform not in valid:
        raise ValueError(f"platform must be one of {sorted(valid)}")
    token = (token or "").strip()
    if not token:
        raise ValueError("A push token is required.")
    if len(token) > 512:
        raise ValueError("Push token exceeds 512 characters.")

    device, created = PushDevice.objects.update_or_create(
        user=user,
        token=token,
        defaults={
            "platform": platform,
            "app_version": (app_version or "")[:40],
            "is_active": True,
            "last_seen_at": timezone.now(),
        },
    )
    logger.info(
        "Push device %s for user %s", "registered" if created else "reactivated",
        user.pk,
    )
    return device


def deactivate_device(*, user, token: str) -> bool:
    """Sign a device out. The row is kept so its delivery history survives."""
    updated = PushDevice.objects.filter(user=user, token=token).update(
        is_active=False, last_seen_at=timezone.now(),
    )
    return bool(updated)


def queue_push(*, user, notification_type: str, title: str, body: str = "",
               link_url: str = "") -> list:
    """
    Record one queued push per active device of ``user``.

    A user with no devices gets no row and no error: push preferences are
    still stored and will apply the moment a device exists.
    """
    devices = list(PushDevice.objects.filter(user=user, is_active=True))
    if not devices:
        logger.debug("Push queued for user %s but no active device", user.pk)
        return []

    rows = [
        PushDelivery(
            device=device,
            notification_type=(notification_type or "notification")[:60],
            title=title[:255],
            body=body or "",
            link_url=(link_url or "")[:500],
            status=PushDelivery.Status.QUEUED,
        )
        for device in devices
    ]
    PushDelivery.objects.bulk_create(rows)
    logger.info("Queued %d push deliveries for user %s", len(rows), user.pk)
    return rows


def pending_for(user) -> Iterable:
    """Queued deliveries for a user's active devices."""
    return (
        PushDelivery.objects
        .filter(device__user=user, status=PushDelivery.Status.QUEUED)
        .select_related("device")
        .order_by("created_at")
    )

# ── Web Push sender (P1 item 12) ────────────────────────────────────────
#
# VAPID configuration comes from the environment (see .env.example):
#   VAPID_PUBLIC_KEY     base64url uncompressed P-256 public key — also
#                        served to the browser for pushManager.subscribe
#   VAPID_PRIVATE_KEY    base64url private key (never leaves the server)
#   VAPID_CLAIMS_EMAIL   contact address for the VAPID "sub" claim
#
# When any of these is missing the sender is *unconfigured*: queued web
# deliveries are marked skipped with the reason. Nothing is ever reported
# sent that was not handed to a push service.

import json
import os


def vapid_config() -> dict:
    """Current VAPID settings from Django settings, falling back to env."""
    from django.conf import settings

    def _get(name):
        return (getattr(settings, name, "") or os.environ.get(name, "")).strip()

    return {
        "public_key": _get("VAPID_PUBLIC_KEY"),
        "private_key": _get("VAPID_PRIVATE_KEY"),
        "claims_email": _get("VAPID_CLAIMS_EMAIL"),
    }


def web_push_configured() -> bool:
    cfg = vapid_config()
    return bool(cfg["public_key"] and cfg["private_key"] and cfg["claims_email"])


def register_web_subscription(*, user, endpoint: str, p256dh: str, auth: str,
                              user_agent: str = ""):
    """Store (or refresh) a browser subscription and mirror it as a
    PushDevice so queue_push covers it. Returns the subscription."""
    from communications.models import WebPushSubscription

    endpoint = (endpoint or "").strip()
    if not endpoint.startswith(("https://", "http://")):
        raise ValueError("A valid push endpoint URL is required.")
    if len(endpoint) > 512:
        raise ValueError("Push endpoint exceeds 512 characters.")
    if not p256dh or not auth:
        raise ValueError("Subscription keys (p256dh, auth) are required.")

    subscription, _created = WebPushSubscription.objects.update_or_create(
        endpoint=endpoint,
        defaults={
            "user": user,
            "p256dh": p256dh[:255],
            "auth": auth[:255],
            "user_agent": (user_agent or "")[:255],
            "is_active": True,
            "last_seen_at": timezone.now(),
        },
    )
    register_device(user=user, token=endpoint, platform="web")
    return subscription


def remove_web_subscription(*, user, endpoint: str) -> bool:
    """Drop a subscription (browser unsubscribed) and deactivate its device."""
    from communications.models import WebPushSubscription

    deleted, _ = WebPushSubscription.objects.filter(
        user=user, endpoint=endpoint,
    ).delete()
    deactivate_device(user=user, token=endpoint)
    return bool(deleted)


def _mark(delivery, status, error=""):
    delivery.status = status
    delivery.error = error[:2000]
    delivery.attempts += 1
    if status == PushDelivery.Status.SENT:
        delivery.sent_at = timezone.now()
    delivery.save(update_fields=["status", "error", "attempts", "sent_at"])


def drain_push_queue(*, user=None, limit: int = 500) -> dict:
    """
    Send queued **web** deliveries via Web Push (pywebpush).

    iOS/Android deliveries are left queued — there is still no APNs/FCM
    sender, and marking them skipped would destroy the record a future
    sender needs. Web deliveries that cannot be sent (unconfigured VAPID,
    missing subscription, pywebpush absent) are marked skipped with the
    reason; a push-service rejection is failed, and a 404/410 (gone)
    deactivates the subscription and device.
    """
    from communications.models import WebPushSubscription

    qs = PushDelivery.objects.filter(
        status=PushDelivery.Status.QUEUED,
    ).select_related("device", "device__user").order_by("created_at")
    if user is not None:
        qs = qs.filter(device__user=user)
    deliveries = list(qs[:limit])

    result = {"sent": 0, "failed": 0, "skipped": 0, "remaining_non_web": 0}
    cfg = vapid_config()
    configured = bool(
        cfg["public_key"] and cfg["private_key"] and cfg["claims_email"])

    webpush = WebPushException = None
    if configured:
        try:
            from pywebpush import WebPushException, webpush  # noqa: F401
        except ImportError:
            configured = False
            cfg = {**cfg, "_missing_lib": True}

    for delivery in deliveries:
        device = delivery.device
        if device.platform != PushDevice.Platform.WEB:
            result["remaining_non_web"] += 1
            continue
        if not configured:
            reason = (
                "pywebpush is not installed"
                if cfg.get("_missing_lib") else
                "web push not configured: set VAPID_PUBLIC_KEY, "
                "VAPID_PRIVATE_KEY and VAPID_CLAIMS_EMAIL"
            )
            _mark(delivery, PushDelivery.Status.SKIPPED, reason)
            result["skipped"] += 1
            continue
        subscription = WebPushSubscription.objects.filter(
            user=device.user, endpoint=device.token, is_active=True,
        ).first()
        if subscription is None:
            _mark(delivery, PushDelivery.Status.SKIPPED,
                  "no active web push subscription for this device")
            result["skipped"] += 1
            continue
        payload = json.dumps({
            "title": delivery.title,
            "body": delivery.body,
            "link_url": delivery.link_url or "/notifications",
            "notification_type": delivery.notification_type,
        })
        claims_email = cfg["claims_email"]
        sub = claims_email if claims_email.startswith("mailto:") \
            else f"mailto:{claims_email}"
        try:
            webpush(
                subscription_info={
                    "endpoint": subscription.endpoint,
                    "keys": {"p256dh": subscription.p256dh,
                             "auth": subscription.auth},
                },
                data=payload,
                vapid_private_key=cfg["private_key"],
                vapid_claims={"sub": sub},
            )
        except WebPushException as exc:
            status_code = getattr(getattr(exc, "response", None),
                                  "status_code", None)
            _mark(delivery, PushDelivery.Status.FAILED,
                  f"push service rejected delivery: {exc}")
            result["failed"] += 1
            if status_code in (404, 410):
                # Subscription is gone at the push service — stop trying.
                WebPushSubscription.objects.filter(
                    pk=subscription.pk).update(is_active=False)
                PushDevice.objects.filter(pk=device.pk).update(
                    is_active=False)
            continue
        except Exception as exc:  # noqa: BLE001 - recorded, never fake-sent
            logger.exception("Web push send failed for delivery %s",
                             delivery.pk)
            _mark(delivery, PushDelivery.Status.FAILED,
                  f"{type(exc).__name__}: {exc}")
            result["failed"] += 1
            continue
        _mark(delivery, PushDelivery.Status.SENT)
        result["sent"] += 1
    return result
