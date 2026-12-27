"""Quiz -> gradebook synchronisation.

Every assessment owns one gradebook column (``Assessment.grade_component``),
created/linked on save and lazily at grading time. When an attempt's
total is finalised (auto-grading or manual essay grading, both of which
funnel through the two grading services), the student's counted score —
per the assessment's ``grading_method`` across their scored attempts —
is written to that column as a ``ScoreEntry``. While manual grading is
pending the total is withdrawn, so the entry returns to pending rather
than presenting a partial score as final.
"""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from django.utils import timezone

ZERO = Decimal("0.00")


def ensure_grade_component(assessment):
    """The assessment's gradebook column, created/linked on first use."""
    from academic.services.gradebook_link import (
        ensure_named_component,
        sync_component,
    )

    max_score = assessment.total_points or Decimal("100")
    hidden = assessment.status != "published"
    if assessment.grade_component_id:
        return sync_component(
            assessment.grade_component,
            max_score=max_score, due_at=assessment.deadline, hidden=hidden,
        )
    component = ensure_named_component(
        assessment.course_offering,
        name=assessment.title,
        description=f"Assessment: {assessment.title}",
        max_score=max_score,
        due_at=assessment.deadline,
        suffix=f"assessment #{assessment.pk}",
        hidden=hidden,
    )
    assessment.grade_component = component
    assessment.save(update_fields=["grade_component", "updated_at"])
    return component


def _counted_percentage(assessment, student):
    """The percentage that counts for ``student``, or None if unscored."""
    attempts = list(
        assessment.attempts.filter(
            student=student, is_preview=False,
            percentage__isnull=False,
            status__in=("submitted", "timed_out"),
        ).order_by("attempt_number", "id")
    )
    if not attempts:
        return None
    percentages = [Decimal(str(a.percentage)) for a in attempts]
    method = assessment.grading_method or "highest"
    if method == "first":
        return percentages[0]
    if method == "last":
        return percentages[-1]
    if method == "average":
        return (sum(percentages) / len(percentages)).quantize(
            ZERO, rounding=ROUND_HALF_UP,
        )
    return max(percentages)


def _students_for(attempt):
    students = [attempt.student]
    if attempt.group_id:
        members = attempt.group.memberships.select_related(
            "enrollment__student",
        ).all()
        seen = {attempt.student_id}
        for member in members:
            student = member.enrollment.student
            if student.id not in seen:
                seen.add(student.id)
                students.append(student)
    return students


def sync_attempt_to_gradebook(attempt):
    """Write the counted score for this attempt's student(s) to the column."""
    if attempt.is_preview:
        return None
    from academic.models import ScoreEntry
    from academic.services import gradebook_service

    assessment = attempt.assessment
    component = ensure_grade_component(assessment)
    is_posted = bool(
        assessment.show_results_after or assessment.grades_released_at
    )
    now = timezone.now()
    entries = []
    for student in _students_for(attempt):
        percentage = _counted_percentage(assessment, student)
        existing = ScoreEntry.objects.filter(
            student=student, component=component,
        ).first()
        if existing is not None and existing.is_locked:
            continue
        old_score = existing.earned_score if existing else None
        old_status = existing.status if existing else ""
        if percentage is None:
            defaults = {
                "earned_score": None, "status": "pending",
                "is_posted": False, "graded_at": None,
            }
        else:
            earned = (
                percentage / Decimal("100") * component.max_score
            ).quantize(ZERO, rounding=ROUND_HALF_UP)
            defaults = {
                "earned_score": earned, "status": "graded",
                "is_posted": is_posted, "graded_at": now,
            }
        entry, was_created = ScoreEntry.objects.update_or_create(
            student=student, component=component, defaults=defaults,
        )
        gradebook_service.log_grade_change(
            entry, "created" if was_created else "updated",
            actor=None, reason="assessment grade sync",
            old_score=old_score, old_status=old_status,
        )
        entries.append(entry)
    return entries
