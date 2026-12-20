"""
Push channel (Phase 4 Sprint 19, task 4).

Mobile is Sprint 24, so there is no APNs/FCM sender here yet. What lands now
is the part that makes a push *preference* real instead of aspirational: the
device registry, and a durable queue row per delivery.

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
    """Queued deliveries for a user's active devices (Sprint 24 drains this)."""
    return (
        PushDelivery.objects
        .filter(device__user=user, status=PushDelivery.Status.QUEUED)
        .select_related("device")
        .order_by("created_at")
    )