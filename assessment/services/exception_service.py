"""
Assessment exception service — per-student overrides on attempt limits
and result visibility.

Blackboard parity Phase B (row #61): gradebook "exceptions" grant an
individual student extra attempts or a personal results-release /
results-hide time without changing the assessment for everyone.

Integration points (thin, so views stay readable):
- effective_max_attempts(assessment, student) → int
- results_visible_to(assessment, student)     → (bool, reason)
- bulk_message_non_starters(offering, ...)    → summary dict
"""

from django.utils import timezone


def effective_max_attempts(assessment, student) -> int:
    """assessment.max_attempts plus any granted exception. 0 = unlimited."""
    from assessment.models import AssessmentException

    base = assessment.max_attempts  # 0 = unlimited
    exception = AssessmentException.objects.filter(
        assessment=assessment,
        student=student,
    ).first()
    if exception and exception.extra_attempts:
        return base + exception.extra_attempts if base else 0  # unlimited stays unlimited
    return base


def attempt_limit_reached(assessment, student, attempts_used: int) -> bool:
    """True when the student has used their effective attempt allowance."""
    limit = effective_max_attempts(assessment, student)
    if limit == 0:
        return False
    return attempts_used >= limit


def results_visible_to(assessment, student) -> tuple[bool, str]:
    """
    Whether `student` may see results right now.

    Precedence:
      1. exception.hide_results_at in the past  → hidden
      2. exception.show_results_at in the past  → visible
      3. assessment.show_results_after          → visible on submission
      4. otherwise                              → hidden until posted
    """
    from assessment.models import AssessmentException

    exception = AssessmentException.objects.filter(
        assessment=assessment,
        student=student,
    ).first()
    now = timezone.now()

    if exception and exception.hide_results_at and now >= exception.hide_results_at:
        return False, "Results are no longer available."
    if exception and exception.show_results_at and now >= exception.show_results_at:
        return True, "Released by your instructor."
    if assessment.show_results_after:
        return True, "Results are released on submission."
    return False, "Results are not released yet."


# ---------------------------------------------------------------------------
# Bulk message non-starters (row #50)
# ---------------------------------------------------------------------------


def non_starters(offering) -> list:
    """
    Actively-enrolled students with zero started/completed content items
    in the offering (Blackboard "message non-starters").
    """
    from academic.models import ContentProgress

    enrollments = offering.enrollments.filter(status="active").select_related("student")
    started = set(
        ContentProgress.objects.filter(
            enrollment__course_offering=offering,
            started_at__isnull=False,
        ).values_list("enrollment_id", flat=True)
    )
    return [e.student for e in enrollments if e.id not in started]


def bulk_message_non_starters(*, offering, actor, subject: str, body: str) -> dict:
    """
    Notify every actively-enrolled student who has not started any content
    in the offering. Returns a summary for the API response.
    """
    from django.core.exceptions import ValidationError

    from communications.models import InAppNotification

    if not (body or "").strip():
        raise ValidationError("Message body must not be empty.")

    recipients = non_starters(offering)
    delivered = 0
    for student in recipients:
        try:
            InAppNotification.objects.create(
                recipient=student,
                title=subject or f"Getting started in {offering.course.code}",
                body=body,
                notification_type=InAppNotification.NotificationType.GENERAL,
            )
            delivered += 1
        except Exception:
            continue  # delivery failures must not abort the batch

    return {
        "offering_id": offering.id,
        "recipients": [s.email for s in recipients],
        "count": delivered,
    }
