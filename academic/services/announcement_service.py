"""
Announcement publishing: scheduling promotion + publish notifications
(P1 item 11, audit F1).

Semantics:

* ``is_published`` + future ``publish_at`` = scheduled. Students never see
  it before ``publish_at`` (enforced in the viewset queryset); staff do.
* The publish action sets ``publish_at`` to now (immediate go-live).
* When a scheduled announcement's time arrives it is promoted — either by
  the ``publish_due_announcements`` management command (run from cron /
  Celery beat) or, as a safety net, check-on-read in the announcement
  viewset. Promotion stamps ``published_at`` and dispatches notifications
  exactly once (``notifications_sent_at`` is the guard; the claim is an
  atomic conditional update so concurrent promoters cannot double-send).
* Notifications go through ``collaboration.notify.dispatch`` so per-user
  preferences and quiet hours apply. In-app always; email only when the
  author opted in with ``send_email_copy``; push only for users who
  explicitly enabled it for announcements.
"""
from __future__ import annotations

import logging

from django.db.models import Q
from django.utils import timezone

logger = logging.getLogger(__name__)


def recipients_for(announcement):
    """Students who should be notified: enrolled (active) for a course
    announcement, every active student for an institution-wide one."""
    from django.contrib.auth import get_user_model

    user_model = get_user_model()
    if announcement.tenant_wide or not announcement.course_offering_id:
        qs = user_model.objects.filter(role="student", is_active=True)
    else:
        qs = user_model.objects.filter(
            enrollments__course_offering_id=announcement.course_offering_id,
            enrollments__status="active",
            is_active=True,
        ).distinct()
    if announcement.author_id:
        qs = qs.exclude(pk=announcement.author_id)
    return list(qs)


def dispatch_notifications(announcement) -> list:
    """Notify recipients once. Returns the dispatcher's per-recipient
    results ([] when already sent or nobody to notify)."""
    from academic.models import Announcement

    now = timezone.now()
    # Atomic claim: only the caller that flips notifications_sent_at from
    # NULL dispatches, so check-on-read racing the cron command is safe.
    claimed = Announcement.objects.filter(
        pk=announcement.pk, notifications_sent_at__isnull=True,
    ).update(notifications_sent_at=now)
    if not claimed:
        return []
    announcement.notifications_sent_at = now

    recipients = recipients_for(announcement)
    if not recipients:
        return []

    from collaboration.models import NotificationPreference
    from collaboration.notify import dispatch

    channels = ["in_app", "push"]
    if announcement.send_email_copy:
        channels.append("email")
    results = dispatch(
        recipients=recipients,
        category=NotificationPreference.Category.ANNOUNCEMENT,
        notification_type="announcement",
        title=announcement.title,
        body=announcement.body,
        link_url="/announcements",
        channels=channels,
    )
    logger.info(
        "Announcement %s notifications dispatched to %d recipients "
        "(email_copy=%s)", announcement.pk, len(recipients),
        announcement.send_email_copy,
    )
    return results


def promote_due_announcements(now=None) -> int:
    """Promote every scheduled announcement whose time has arrived.

    Returns how many were promoted. Safe to call repeatedly and from
    several processes at once (see the claim in dispatch_notifications).
    """
    from academic.models import Announcement

    now = now or timezone.now()
    due = Announcement.objects.filter(
        is_published=True,
        publish_at__isnull=False,
        publish_at__lte=now,
        notifications_sent_at__isnull=True,
    )
    promoted = 0
    for announcement in due:
        if not announcement.published_at:
            Announcement.objects.filter(
                pk=announcement.pk, published_at__isnull=True,
            ).update(published_at=announcement.publish_at)
            announcement.published_at = announcement.publish_at
        dispatch_notifications(announcement)
        promoted += 1
    return promoted


def publish_now(announcement):
    """Immediate publish (the publish action): go live now + notify."""
    now = timezone.now()
    announcement.is_published = True
    announcement.publish_at = now
    announcement.published_at = now
    announcement.save(update_fields=["is_published", "publish_at", "published_at"])
    dispatch_notifications(announcement)
    return announcement


def sync_after_save(announcement, *, was_published: bool, old_publish_at):
    """Reconcile scheduling state after a create/update through the API.

    * Published with a future ``publish_at`` → scheduled: not live yet,
      no notifications, ``published_at`` cleared.
    * Published with a past/absent ``publish_at`` → live now: stamp times
      and notify (once — ``notifications_sent_at`` guards edits of an
      already-live announcement).
    * Unpublished → clear live stamps so a later publish re-notifies.
    """
    now = timezone.now()
    fields = []
    if not announcement.is_published:
        if announcement.published_at is not None:
            announcement.published_at = None
            fields.append("published_at")
        if announcement.notifications_sent_at is not None:
            announcement.notifications_sent_at = None
            fields.append("notifications_sent_at")
    elif announcement.publish_at and announcement.publish_at > now:
        # Scheduled (or rescheduled into the future).
        if announcement.published_at is not None:
            announcement.published_at = None
            fields.append("published_at")
        if announcement.notifications_sent_at is not None and (
            old_publish_at != announcement.publish_at
        ):
            announcement.notifications_sent_at = None
            fields.append("notifications_sent_at")
    else:
        if not announcement.publish_at:
            announcement.publish_at = now
            fields.append("publish_at")
        if not announcement.published_at:
            announcement.published_at = now
            fields.append("published_at")
    if fields:
        announcement.save(update_fields=fields)
    if (
        announcement.is_published
        and announcement.publish_at
        and announcement.publish_at <= now
    ):
        dispatch_notifications(announcement)
    return announcement


def student_visible_q(now=None) -> Q:
    """Q for what a student may see: published and not scheduled ahead."""
    now = now or timezone.now()
    return Q(is_published=True) & (
        Q(publish_at__isnull=True) | Q(publish_at__lte=now)
    )
