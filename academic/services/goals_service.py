"""
Goals / Outcomes reporting service (T-BB-03).

Course Goal Coverage: for each goal aligned to content in a course, show
covered/gap by curricular area.
Course Goal Performance: per-goal average of aligned assessment scores vs
target, downloadable as PDF/CSV.

Data is derived from ContentItem/AssessmentComponent records and the
alignments; never hand-entered.
"""

from __future__ import annotations

from django.db.models import Avg

from academic.models import AssessmentComponent, ContentItem
from academic.models.goals import (
    AssessmentGoalAlignment,
    ContentGoalAlignment,
    Goal,
)
from academic.models.gradebook import ScoreEntry


def goals_for_course(course) -> list[Goal]:
    """Goals whose alignments appear anywhere in this course."""
    item_ids = ContentItem.objects.filter(module__course=course).values_list("id", flat=True)
    offering_ids = course.offerings.values_list("id", flat=True)
    component_ids = AssessmentComponent.objects.filter(
        course_offering_id__in=offering_ids
    ).values_list("id", flat=True)

    goal_ids = set(
        ContentGoalAlignment.objects.filter(content_item_id__in=item_ids).values_list(
            "goal_id", flat=True
        )
    )
    goal_ids |= set(
        AssessmentGoalAlignment.objects.filter(component_id__in=component_ids).values_list(
            "goal_id", flat=True
        )
    )
    return list(Goal.objects.filter(id__in=goal_ids))


def course_goal_coverage(course) -> dict:
    """
    Coverage per goal: which content items are aligned, and what fraction of
    the course's published content is covered by the goal's alignments.
    """
    items = list(
        ContentItem.objects.filter(module__course=course, is_published=True).select_related(
            "module"
        )
    )
    item_ids = [i.id for i in items]
    alignments = list(
        ContentGoalAlignment.objects.filter(content_item_id__in=item_ids).select_related(
            "goal", "content_item"
        )
    )
    by_goal: dict[int, list] = {}
    for al in alignments:
        by_goal.setdefault(al.goal_id, []).append(al.content_item)

    coverage = []
    total_items = len(items) or 1
    for goal in goals_for_course(course):
        aligned = by_goal.get(goal.id, [])
        coverage.append(
            {
                "goal_id": goal.id,
                "code": goal.code,
                "statement": goal.statement,
                "area": goal.area,
                "aligned_items": [i.id for i in aligned],
                "aligned_count": len(aligned),
                "coverage_proportion": round(len(aligned) / total_items, 4),
            }
        )
    return {"course_id": course.id, "goals": coverage}


def course_goal_performance(course) -> dict:
    """
    Per-goal average score from aligned assessment components vs target.
    """
    offering_ids = list(course.offerings.values_list("id", flat=True))
    if not offering_ids:
        return {"course_id": course.id, "goals": []}

    components = list(AssessmentComponent.objects.filter(course_offering_id__in=offering_ids))
    component_ids = [c.id for c in components]
    alignments = list(
        AssessmentGoalAlignment.objects.filter(component_id__in=component_ids).select_related(
            "goal", "component"
        )
    )
    by_goal: dict[int, list] = {}
    for al in alignments:
        by_goal.setdefault(al.goal_id, []).append(al.component)

    performance = []
    for goal in goals_for_course(course):
        comps = by_goal.get(goal.id, [])
        entries = ScoreEntry.objects.filter(component_id__in=[c.id for c in comps]).exclude(
            status__in=["excused", "exempt", "pending"]
        )
        avg = entries.aggregate(avg=Avg("earned_score"))["avg"]
        avg = round(float(avg), 2) if avg is not None else None
        performance.append(
            {
                "goal_id": goal.id,
                "code": goal.code,
                "statement": goal.statement,
                "area": goal.area,
                "aligned_components": [c.id for c in comps],
                "average_score": avg,
                "target_score": float(goal.target_score),
                "met": avg is not None and avg >= float(goal.target_score),
            }
        )
    return {"course_id": course.id, "goals": performance}
