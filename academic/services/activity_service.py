"""
Course activity series — weekly content completions and assessment submissions
for one offering (Blackboard parity row #51).

Two surfaces read it: the activity report endpoint
(``/api/activity-reports/course/``, the ``ActivityReport`` panel in the
gradebook) and the course analytics tab, which needs the same eight weeks
reduced to per-week totals. It lives here rather than in a view module because
the definition of "a week's activity" is a policy question — ISO weeks, eight
of them, completions attributed to the week they completed and submissions to
the week they were submitted — and two copies of that policy would eventually
disagree about which week a student's work belongs to.
"""

from __future__ import annotations

from datetime import timedelta

from django.utils import timezone

#: How many weeks the series covers, most recent last.
WEEKS = 8


def week_key(value) -> tuple:
    """ISO ``(year, week)`` — the bucket a moment belongs to."""
    return value.isocalendar()[:2]


def course_activity(offering, *, weeks: int = WEEKS) -> dict:
    """
    Weekly buckets of content completions and assessment submissions.

    Per-student attribution (``completions``/``submissions`` keyed by name) is
    what the activity panel renders; the analytics tab totals the same buckets,
    which is why the caller is free to reduce them rather than the service
    having a second, totals-only path.
    """
    from academic.models import ContentProgress
    from assessment.models import AssessmentAttempt

    now = timezone.now()
    start = now - timedelta(weeks=weeks)

    progress = ContentProgress.objects.filter(
        enrollment__course_offering=offering,
        completed_at__gte=start,
    ).values_list("enrollment_id", "completed_at")
    submissions = AssessmentAttempt.objects.filter(
        assessment__course_offering=offering,
        status="submitted",
        submitted_at__gte=start,
    ).values_list("student_id", "submitted_at")

    enrollment_names: dict[int, str] = {}
    student_names: dict[int, str] = {}
    for enrollment in offering.enrollments.filter(status="active").select_related("student"):
        enrollment_names[enrollment.id] = enrollment.student.get_full_name()
        student_names[enrollment.student_id] = enrollment.student.get_full_name()

    completion_buckets: dict[tuple, dict] = {}
    for enrollment_id, completed_at in progress:
        bucket = completion_buckets.setdefault(week_key(completed_at), {})
        bucket[enrollment_id] = bucket.get(enrollment_id, 0) + 1

    submission_buckets: dict[tuple, dict] = {}
    for student_id, submitted_at in submissions:
        bucket = submission_buckets.setdefault(week_key(submitted_at), {})
        bucket[student_id] = bucket.get(student_id, 0) + 1

    series = []
    for offset in range(weeks):
        week_start = (now - timedelta(weeks=weeks - 1 - offset)).replace(
            hour=0,
            minute=0,
            second=0,
            microsecond=0,
        )
        key = week_key(week_start)
        series.append(
            {
                "week": week_start.date().isoformat(),
                "completions": {
                    enrollment_names.get(eid, f"enrollment {eid}"): count
                    for eid, count in completion_buckets.get(key, {}).items()
                },
                "submissions": {
                    student_names.get(sid, f"student {sid}"): count
                    for sid, count in submission_buckets.get(key, {}).items()
                },
            }
        )
    return {"offering_id": offering.id, "weeks": series}
