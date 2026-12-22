"""
Celery tasks for the academic app.

Suggested-features 3.2 — Scheduled Course Offering Archival & Freeze Automation:
a Celery Beat task evaluates term end dates and transitions offerings whose
term has ended (plus a grace period) into the ``complete`` read-only state
enforced by OfferingFreezeMixin (academic/api/phase_f_views.py).

Beat schedule lives in flexicash/settings.py CELERY_BEAT_SCHEDULE.
"""
import logging

from celery import shared_task

logger = logging.getLogger(__name__)

#: Default grace period (days) after a term's end_date before an offering is
#: frozen. Registrar may still reopen manually; the freeze only automates the
#: end-of-term seal.
DEFAULT_GRACE_DAYS = 7


def freeze_offerings_for_ended_terms(*, grace_days: int = DEFAULT_GRACE_DAYS, now=None) -> dict:
    """Transition open/closed offerings whose term has ended into 'complete'.

    Idempotent: offerings already complete/cancelled/draft are untouched.
    Returns a summary dict so both the Celery task and management command can
    report on it.
    """
    from datetime import timedelta

    from django.utils import timezone

    from academic.models import CourseOffering, Term

    now = now or timezone.now()
    cutoff = (now - timedelta(days=grace_days)).date()

    frozen_ids: list[int] = []
    # 'open' and 'closed' are the live teaching states; 'draft' offerings were
    # never opened, and complete/cancelled need no transition.
    stale = CourseOffering.objects.filter(
        status__in=("open", "closed"),
        term__end_date__lt=cutoff,
    ).select_related("term", "course")

    for offering in stale:
        offering.status = "complete"
        offering.save(update_fields=["status", "updated_at"])
        frozen_ids.append(offering.id)
        logger.info(
            "Auto-froze offering %s (%s %s, term %s ended %s)",
            offering.id, offering.course.code, offering.section,
            offering.term.code, offering.term.end_date,
        )

    return {
        "frozen_count": len(frozen_ids),
        "frozen_offering_ids": frozen_ids,
        "grace_days": grace_days,
        "cutoff_date": str(cutoff),
    }


@shared_task(name="academic.tasks.freeze_completed_offerings")
def freeze_completed_offerings(grace_days: int = DEFAULT_GRACE_DAYS) -> dict:
    """Beat task: seal offerings whose term ended more than grace_days ago."""
    return freeze_offerings_for_ended_terms(grace_days=grace_days)

@shared_task(name="academic.tasks.publish_due_announcements")
def publish_due_announcements() -> dict:
    """Beat task (P1 F1): promote scheduled announcements whose
    publish_at has arrived and dispatch their notifications exactly once.
    Check-on-read in the announcement viewset covers correctness between
    runs; this ensures notifications go out even if nobody lists them."""
    from django.core.management import call_command
    from io import StringIO

    out = StringIO()
    call_command("publish_due_announcements", stdout=out)
    return {"output": out.getvalue().strip()}


@shared_task(name="academic.tasks.drain_push_queue")
def drain_push_queue() -> dict:
    """Beat task (P1 F5): drain queued Web Push deliveries. Unconfigured
    VAPID marks deliveries skipped with reason (never fake-sent)."""
    from collaboration.push import drain_push_queue as _drain

    return _drain()
