"""Phase 4 gradebook aggregation, categories, report visibility and history."""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from statistics import median

from academic.models import (
    AssessmentComponent,
    GradebookSettings,
    GradeCategory,
    GradeHistory,
    GradingScale,
    ScoreEntry,
)

TWO = Decimal("0.01")
ZERO = Decimal("0.00")
_UNSET = object()


def _decimal(value):
    if value is None:
        return None
    return Decimal(str(value))


def _item_node(component, entry):
    excluded = bool(
        entry is not None
        and (entry.is_excluded or entry.status in ("excused", "exempt"))
    )
    hidden = bool(component.hidden or (entry is not None and entry.is_hidden))
    empty = False
    score = ZERO
    if excluded:
        score = ZERO
    elif entry is None or entry.status == "pending":
        empty = True
    elif entry.status == "missing":
        score = ZERO
    elif entry.earned_score is None:
        empty = True
    else:
        score = Decimal(str(entry.earned_score))
    maximum = Decimal(str(component.max_score or 0))
    if excluded or empty or maximum <= 0:
        percentage = ZERO if not (excluded or empty) else None
    else:
        ratio = score / maximum
        if ratio < 0:
            ratio = Decimal("0")
        if ratio > 1:
            ratio = Decimal("1")
        percentage = (ratio * Decimal("100")).quantize(TWO, rounding=ROUND_HALF_UP)
    return {
        "kind": "item",
        "id": component.id,
        "name": component.name,
        "score": score,
        "max_score": maximum,
        "weight": Decimal(str(component.weight or 0)),
        "percentage": percentage,
        "empty": empty,
        "excluded": excluded,
        "extra_credit": bool(component.is_extra_credit),
        "hidden": hidden,
        "status": entry.status if entry is not None else "pending",
        "is_overridden": bool(entry and entry.is_overridden),
        "is_locked": bool(entry and entry.is_locked),
    }


def _aggregate(nodes, method, keep_highest=0, drop_lowest=0,
               aggregate_only_graded=True):
    kept = []
    for node in nodes:
        if node.get("excluded"):
            continue
        if node.get("empty"):
            if aggregate_only_graded:
                continue
            node = {**node, "score": ZERO, "percentage": ZERO}
        kept.append(node)
    selectable = [n for n in kept if not n.get("extra_credit")]
    extras = [n for n in kept if n.get("extra_credit")]
    if drop_lowest or keep_highest:
        ordered = sorted(selectable, key=lambda n: n["percentage"] or ZERO)
        drop = min(drop_lowest or 0, max(len(ordered) - 1, 0))
        if drop:
            ordered = ordered[drop:]
        keep = keep_highest or 0
        if keep and len(ordered) > keep:
            ordered = ordered[-keep:]
        selected = ordered + extras
    else:
        selected = kept
    if not selected:
        return {"percentage": ZERO, "counted": 0}
    values = [n["percentage"] or ZERO for n in selected]

    def _weighted():
        total_weight = sum((n.get("weight") or ZERO) for n in selected)
        if total_weight <= 0:
            return sum(values) / Decimal(len(selected))
        return sum(
            (n["percentage"] or ZERO) * (n.get("weight") or ZERO)
            for n in selected
        ) / total_weight

    def _simple_weighted():
        total_max = sum((n.get("max_score") or ZERO) for n in selected)
        if total_max <= 0:
            return ZERO
        earned = sum((n.get("score") or ZERO) for n in selected)
        return earned / total_max * Decimal("100")

    def _natural():
        non_extra = [n for n in selected if not n.get("extra_credit")]
        total_max = sum((n.get("max_score") or ZERO) for n in non_extra)
        if total_max <= 0:
            return ZERO
        earned = sum((n.get("score") or ZERO) for n in selected)
        return earned / total_max * Decimal("100")

    def _extra_credit():
        non_extra = [n for n in selected if not n.get("extra_credit")]
        if not non_extra:
            return ZERO
        return sum(values) / Decimal(len(non_extra))

    if method == "mean":
        raw = sum(values) / Decimal(len(selected))
    elif method == "weighted":
        raw = _weighted()
    elif method == "simple_weighted":
        raw = _simple_weighted()
    elif method == "natural":
        raw = _natural()
    elif method == "extra_credit":
        raw = _extra_credit()
    elif method == "median":
        raw = Decimal(str(median(sorted(values))))
    elif method == "min":
        raw = min(values)
    elif method == "max":
        raw = max(values)
    elif method == "mode":
        counts = {}
        for value in values:
            key = value.quantize(TWO, rounding=ROUND_HALF_UP)
            counts[key] = counts.get(key, 0) + 1
        raw = max(sorted(counts), key=lambda k: counts[k])
    else:
        raw = ZERO
    return {
        "percentage": Decimal(raw).quantize(TWO, rounding=ROUND_HALF_UP),
        "counted": len(selected),
    }


def grading_scale_for(offering):
    """The course's grading scale, with bands prefetched, or None."""
    scale_id = offering.course.grading_scale_id
    if not scale_id:
        return None
    return (
        GradingScale.objects.filter(pk=scale_id)
        .prefetch_related("grade_points")
        .first()
    )


def calculate_student(offering, student, scale=_UNSET):
    """Calculate one student's gradebook tree with categories and flags.

    Pass `scale` (from `grading_scale_for`) to reuse one loaded scale across
    many students. When left out, the course scale is loaded here.
    """
    settings_obj, _ = GradebookSettings.objects.get_or_create(
        course_offering=offering,
    )
    categories = list(
        GradeCategory.objects.filter(course_offering=offering).order_by("order", "id")
    )
    components = list(
        AssessmentComponent.objects.filter(course_offering=offering).order_by("order", "id")
    )
    entries = {
        entry.component_id: entry
        for entry in ScoreEntry.objects.filter(
            student=student, component__course_offering=offering,
        )
    }
    child_categories = {}
    for category in categories:
        child_categories.setdefault(category.parent_id, []).append(category)
    category_components = {}
    for component in components:
        category_components.setdefault(component.category_id, []).append(component)

    def build_category(category):
        nodes = [build_category(child) for child in child_categories.get(category.id, [])]
        nodes += [
            _item_node(component, entries.get(component.id))
            for component in category_components.get(category.id, [])
        ]
        result = _aggregate(
            nodes, category.aggregation, category.keep_highest,
            category.drop_lowest, category.aggregate_only_graded,
        )
        return {
            "kind": "category",
            "id": category.id,
            "name": category.name,
            "weight": Decimal(str(category.weight or 0)),
            "hidden": category.hidden,
            "percentage": result["percentage"] if result["counted"] else None,
            "empty": result["counted"] == 0,
            "counted": result["counted"],
            "children": nodes,
        }

    root_nodes = [build_category(c) for c in child_categories.get(None, [])]
    root_nodes += [
        _item_node(component, entries.get(component.id))
        for component in category_components.get(None, [])
    ]
    root = _aggregate(root_nodes, settings_obj.aggregation)
    if scale is _UNSET:
        scale = grading_scale_for(offering)
    band = scale.grade_for_percentage(root["percentage"]) if scale else None
    return {
        "offering": offering.id,
        "student": student.id,
        "aggregation": settings_obj.aggregation,
        "total": root["percentage"],
        "percentage": root["percentage"],
        "letter_grade": band.letter_grade if band else None,
        "grade_point": str(band.grade_point) if band else None,
        "grading_scale_name": scale.name if scale else None,
        "counted": root["counted"],
        "breakdown": root_nodes,
    }


def _student_node(node):
    if node.get("hidden") or node.get("excluded"):
        return None
    if node["kind"] == "category":
        children = [
            child for child in (_student_node(c) for c in node["children"]) if child
        ]
        return {
            "kind": "category",
            "id": node["id"],
            "name": node["name"],
            "percentage": node["percentage"],
            "children": children,
        }
    return {
        "kind": "item",
        "id": node["id"],
        "name": node["name"],
        "percentage": node["percentage"],
    }


def report_for_student(offering, student):
    """Student-facing report. Hidden and excluded grades are removed."""
    result = calculate_student(offering, student)
    visible = [
        node for node in (_student_node(n) for n in result["breakdown"]) if node
    ]
    return {
        "offering": offering.id,
        "student": student.id,
        "aggregation": result["aggregation"],
        "total": result["total"],
        "letter_grade": result["letter_grade"],
        "grade_point": result["grade_point"],
        "grading_scale_name": result["grading_scale_name"],
        "breakdown": visible,
    }


def log_grade_change(entry, action, *, actor=None, reason="",
                     old_score=None, old_status=""):
    """Record one grade change in the history table."""
    actor_id = getattr(actor, "pk", None)
    return GradeHistory.objects.create(
        course_offering_id=entry.component.course_offering_id,
        student=entry.student,
        component=entry.component,
        action=action,
        old_score=old_score,
        new_score=entry.earned_score,
        old_status=old_status or "",
        new_status=entry.status,
        reason=reason or "",
        changed_by_id=actor_id,
    )
