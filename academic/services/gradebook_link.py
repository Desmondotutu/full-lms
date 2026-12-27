"""Shared gradebook-column linking for graded activities.

Assignments, quizzes and graded conversations each own one
``AssessmentComponent`` (gradebook column) in their offering. The column
is created on first use and linked from the activity, so a title
collision with a manually created component gets a suffixed column
instead of hijacking it. Weight follows the conversation precedent:
``min(max_score, 100)`` — the aggregation normalises by graded weight,
and instructors can rebalance weights in gradebook settings.
"""
from __future__ import annotations

from decimal import Decimal

from django.db.models import Max


def ensure_named_component(offering, *, name, description, max_score,
                           due_at=None, suffix="", hidden=False):
    """Get-or-create a uniquely named gradebook column in ``offering``."""
    from academic.models.gradebook import AssessmentComponent

    max_score = Decimal(str(max_score or 100))
    if max_score <= 0:
        max_score = Decimal("100")
    column_name = name[:255]
    if AssessmentComponent.objects.filter(
        course_offering=offering, name=column_name,
    ).exists():
        column_name = f"{name} ({suffix})"[:255] if suffix else f"{name} (2)"[:255]
    highest_order = AssessmentComponent.objects.filter(
        course_offering=offering,
    ).aggregate(highest=Max("order"))["highest"] or 0
    return AssessmentComponent.objects.create(
        course_offering=offering,
        name=column_name,
        description=description,
        max_score=max_score,
        weight=min(max_score, Decimal("100")),
        order=highest_order + 1,
        due_at=due_at,
        hidden=hidden,
    )


def sync_component(component, *, max_score=None, due_at=None, hidden=None):
    """Keep an auto-created column's max/due date aligned with its activity."""
    updates = []
    if max_score is not None:
        max_score = Decimal(str(max_score or 100))
        if max_score > 0 and component.max_score != max_score:
            component.max_score = max_score
            updates.append("max_score")
    if component.due_at != due_at:
        component.due_at = due_at
        updates.append("due_at")
    if hidden is not None and component.hidden != hidden:
        component.hidden = hidden
        updates.append("hidden")
    if updates:
        component.save(update_fields=[*updates, "updated_at"])
    return component
