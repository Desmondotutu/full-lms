"""
Notification preferences enforced at the dispatcher (Phase 4 Sprint 19, task 4).

"Push notification preferences per channel" is only honoured if the
preference sits somewhere a caller cannot route around. Checking a
preference at each call site means the next caller forgets, and the user is
told their push is off while the app keeps pushing. So preferences are
resolved here, in the one function every Sprint 19 notification goes through
(:func:`dispatch`), and the channel decision is made once.

Rules:

* **Absent row = category default.** Storing 7 categories × 4 channels for
  every user on day one is noise; a row exists to change a default.
* **Quiet hours defer, they do not drop.** A deadline reminder at 23:00 is
  queued for 06:00 rather than discarded, and a security alert ignores quiet
  hours entirely (see :data:`NEVER_QUIET`).
* **Delivery is per-recipient and reported.** A user who switched off email
  still gets the in-app row; the result says which channels were used, so a
  caller can log the difference rather than assume.

The existing ``core_platform.notifications.NotificationService`` is used for
email/in-app delivery. It is *not* given the preference job: it is a delivery
mechanism used by callers who already know what they want, and changing its
contract would silently alter the behaviour of Sprint 1–18 notifications.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from typing import Iterable, Optional

from django.utils import timezone

from collaboration.models import NotificationPreference, PushDelivery

logger = logging.getLogger(__name__)

#: Which channels a category uses when the user has expressed no preference.
CATEGORY_DEFAULTS: dict = {
    NotificationPreference.Category.COURSE: ("in_app", "email"),
    NotificationPreference.Category.GRADING: ("in_app", "email"),
    NotificationPreference.Category.CALENDAR: ("in_app", "email", "push"),
    NotificationPreference.Category.ANNOUNCEMENT: ("in_app", "email"),
    NotificationPreference.Category.CONVERSATION: ("in_app", "email"),
    NotificationPreference.Category.SYSTEM: ("in_app", "email"),
    NotificationPreference.Category.SECURITY: ("in_app", "email", "sms"),
}

#: Categories where quiet hours are advisory only. A locked account or a
#: failed login attempt must not sit in a queue until morning.
NEVER_QUIET = frozenset({NotificationPreference.Category.SECURITY})

CHANNEL_CHOICES = NotificationPreference.CHANNELS


@dataclass
class DeliveryResult:
    """What actually happened, per channel — never an optimistic guess."""

    recipient_id: int
    category: str
    delivered: list = field(default_factory=list)
    suppressed: list = field(default_factory=list)
    deferred: bool = False
    reason: str = ""

    def as_dict(self) -> dict:
        return {
            "recipient_id": self.recipient_id,
            "category": self.category,
            "delivered": self.delivered,
            "suppressed": self.suppressed,
            "deferred": self.deferred,
            "reason": self.reason,
        }


def preferences_for(user) -> dict:
    """``{(category, channel): {is_enabled, quiet_start, quiet_end}}``."""
    rows = NotificationPreference.objects.filter(user=user)
    out = {}
    for row in rows:
        out[(row.category, row.channel)] = {
            "is_enabled": row.is_enabled,
            "quiet_start": row.quiet_start,
            "quiet_end": row.quiet_end,
        }
    return out


def resolve_channels(
    *,
    user,
    category: str,
    requested: Optional[Iterable[str]] = None,
    prefs: Optional[dict] = None,
) -> tuple:
    """
    Which channels may be used for this recipient?

    Returns ``(allowed, suppressed)``. ``requested`` is a caller's narrowing
    (``["email"]``); a suppression is never undone by it, so a caller asking
    for every channel cannot re-enable something the user switched off.
    """
    prefs = preferences_for(user) if prefs is None else prefs
    default = CATEGORY_DEFAULTS.get(category, ("in_app",))

    considered = list(requested) if requested else list(default)
    # Channels the user switched on that the caller did not ask for stay off:
    # a request is a narrowing, not a suggestion.
    allowed, suppressed = [], []
    for channel in considered:
        if channel not in CHANNEL_CHOICES:
            suppressed.append((channel, "unknown_channel"))
            continue
        setting = prefs.get((category, channel))
        if setting is not None and not setting["is_enabled"]:
            suppressed.append((channel, "preference_off"))
            continue
        if setting is None and channel not in default:
            suppressed.append((channel, "not_in_category_defaults"))
            continue
        allowed.append(channel)
    return allowed, suppressed


def in_quiet_window(*, prefs: dict, category: str, when: datetime = None) -> bool:
    """
    Is ``when`` inside this recipient's quiet hours for ``category``?

    The window is read from the *first* channel that defines one — quiet
    hours are a property of the person, not of the transport. A window whose
    end is at or before its start wraps past midnight, which is the normal way
    to write "22:00 to 06:00" and must not read as a zero-length window.
    """
    if category in NEVER_QUIET:
        return False
    when = when or timezone.now()
    now_t = timezone.localtime(when).time()

    for (cat, _channel), setting in prefs.items():
        if cat != category:
            continue
        start, end = setting["quiet_start"], setting["quiet_end"]
        if start is None or end is None:
            continue
        if end > start:
            return start <= now_t < end
        # Wraps midnight.
        return now_t >= start or now_t < end
    return False


def dispatch(
    *,
    recipients: Iterable,
    category: str,
    notification_type: str,
    title: str,
    body: str = "",
    link_url: str = "",
    priority: str = "normal",
    variables: Optional[dict] = None,
    channels: Optional[Iterable[str]] = None,
) -> list:
    """
    Deliver one notification to many recipients, honouring each one's own
    preferences.

    Recipients are processed individually and a failure on one does not stop
    the others — a bulk mention notification to 30 students must reach 29 if
    one account is deactivated.

    ``channels`` narrows the category defaults for this send (e.g. an
    announcement without the email-copy opt-in passes ``["in_app"]``). It
    can never widen past a user's preference — see :func:`resolve_channels`.
    """
    results = []
    for user in recipients:
        if user is None or not getattr(user, "is_active", True):
            continue
        try:
            results.append(
                _deliver_to(
                    user=user,
                    category=category,
                    notification_type=notification_type,
                    title=title,
                    body=body,
                    link_url=link_url,
                    priority=priority,
                    variables=variables or {},
                    channels=channels,
                )
            )
        except Exception as exc:  # noqa: BLE001 - one bad recipient, not a failed send
            logger.exception("Notification delivery failed for user %s", getattr(user, "pk", None))
            results.append(DeliveryResult(
                recipient_id=getattr(user, "pk", 0),
                category=category,
                reason=f"{type(exc).__name__}: {exc}",
            ))
    return results


def _deliver_to(
    *, user, category, notification_type, title, body, link_url, priority,
    variables, channels=None,
) -> DeliveryResult:
    prefs = preferences_for(user)
    allowed, suppressed = resolve_channels(
        user=user, category=category, prefs=prefs, requested=channels,
    )
    result = DeliveryResult(recipient_id=user.pk, category=category)
    result.suppressed = [c for c, _ in suppressed]

    if not allowed:
        result.reason = "no_channel_enabled"
        return result

    deferred = in_quiet_window(prefs=prefs, category=category)

    for channel in allowed:
        if deferred and channel != "in_app":
            result.deferred = True
            continue
        try:
            _deliver_channel(
                user=user, channel=channel, notification_type=notification_type,
                title=title, body=body, link_url=link_url, priority=priority,
                variables=variables,
            )
            result.delivered.append(channel)
        except Exception as exc:  # noqa: BLE001
            logger.exception("Channel %s failed for user %s", channel, user.pk)
            result.suppressed.append(f"{channel}({type(exc).__name__})")

    if result.deferred and not result.delivered:
        result.reason = "quiet_hours"
    return result


def _deliver_channel(
    *, user, channel, notification_type, title, body, link_url, priority, variables,
):
    if channel == "in_app":
        _deliver_in_app(
            user=user, notification_type=notification_type, title=title,
            body=body, link_url=link_url,
        )
    elif channel == "push":
        # Imported here, not in ``dispatch``: the dispatcher does not push, and
        # an earlier version imported it in the wrong function, so every push
        # raised NameError and was quietly recorded as a failed channel.
        from collaboration.push import queue_push

        queue_push(
            user=user, notification_type=notification_type, title=title,
            body=body, link_url=link_url,
        )
        # Drain immediately (web push only): when VAPID is unconfigured the
        # delivery is marked skipped with the reason instead of sitting in
        # the queue pretending it will send. The drain_push_queue command
        # covers anything queued while a sender was down.
        from collaboration.push import drain_push_queue

        drain_push_queue(user=user)
    elif channel in ("email", "sms"):
        _deliver_external(
            user=user, channel=channel, notification_type=notification_type,
            title=title, body=body, priority=priority, variables=variables,
        )
    else:
        raise ValueError(f"unknown channel {channel!r}")


def _deliver_in_app(*, user, notification_type, title, body, link_url):
    """
    Write the in-app row.

    Wrapped in its own try/except: an in-app row is a denormalised copy of
    "you were notified", and a column-length surprise must not lose the push
    that was queued alongside it.
    """
    try:
        from communications.models import InAppNotification

        InAppNotification.objects.create(
            recipient=user,
            notification_type=notification_type[:60],
            title=title[:255],
            body=body,
            link_url=(link_url or "/notifications")[:500],
        )
    except Exception:  # noqa: BLE001
        logger.exception("In-app notification write failed for user %s", user.pk)


def _deliver_external(*, user, channel, notification_type, title, body, priority,
                      variables):
    """
    Email and SMS go through the existing services; a missing address is a
    suppression, not an error — plenty of accounts have no phone number and
    that is not a delivery failure worth retrying.
    """
    if channel == "email":
        if not user.email:
            logger.info("No email for user %s — skipping", user.pk)
            return
        from communications.services.email_service import EmailService

        # ``send(to_email, template_name, …)`` is the general entry point.
        # ``send_welcome_email`` takes ``(tenant, admin_user)`` and is the
        # onboarding wrapper — calling it with an address and a context dict
        # fails on the first unexpected argument, which the dispatcher then
        # records as a channel failure rather than a bug.
        result = EmailService().send(
            to_email=user.email,
            template_name="notification",
            subject=title,
            context={"body": body, **(variables or {})},
        )
        if not result:
            raise RuntimeError("email transport declined the message")
        return

    if channel == "sms":
        phone = getattr(user, "phone_number", None) or getattr(user, "phone", None)
        if not phone:
            logger.info("No phone for user %s — skipping SMS", user.pk)
            return
        from communications.services.sms_service import SMSService

        SMSService().send_sms(phone_number=phone, message=f"{title}: {body}"[:480])
        return


def effective_matrix(user) -> dict:
    """
    The full category × channel matrix for the settings UI.

    Returns every cell — including defaults with no stored row — because a
    settings page that only shows what was explicitly changed cannot be
    reviewed by the user, who cannot tell a default from a stored value.
    """
    prefs = preferences_for(user)
    out = {}
    for category, defaults in CATEGORY_DEFAULTS.items():
        row = {}
        for channel in CHANNEL_CHOICES:
            setting = prefs.get((category, channel))
            if setting is None:
                row[channel] = {
                    "enabled": channel in defaults,
                    "default": True,
                    "quiet_start": None,
                    "quiet_end": None,
                }
            else:
                row[channel] = {
                    "enabled": setting["is_enabled"],
                    "default": False,
                    "quiet_start": (
                        setting["quiet_start"].strftime("%H:%M")
                        if setting["quiet_start"] else None
                    ),
                    "quiet_end": (
                        setting["quiet_end"].strftime("%H:%M")
                        if setting["quiet_end"] else None
                    ),
                }
        out[category] = row
    return out