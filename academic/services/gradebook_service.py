"""Phase 4 gradebook aggregation, categories, report visibility and history.

Overall grade modes (E11): ``CourseOffering.overall_grade_mode`` is read
everywhere a total is computed here —
  * ``weighted``: the category-tree aggregation (GradebookSettings),
  * ``points``: cumulative points earned / points possible,
  * ``advanced``: a formula over item/category/calculation totals
    (ratios 0–1) evaluated with the safe formula engine.

Calculated columns (E12) are computed for every student, displayed in
the grid/report, and — when ``is_published`` — included in the total
with their weight. Unpublished columns are staff-only and excluded
from totals.

Automatic zeros (E14): when ``GradebookSettings.auto_zero_enabled`` is
on, past-due unsubmitted items materialise as missing ScoreEntries and
count as zero. Exempt/excused entries are never auto-zeroed (E24).

Post grades (E17): students only see posted grades. ``report_for_student``
(and the grid/list APIs) hide unposted grades and exclude them from the
student's total, mirroring assignment grade release
(``workflow_state="released"``). Staff calculations are unaffected.
Hidden items/categories (E10) are removed from student breakdowns but
still count in totals (existing Moodle-style behaviour).
"""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from statistics import median

from django.apps import apps
from django.core.exceptions import ValidationError
from django.utils import timezone

from academic.models import (
    AssessmentComponent,
    GradebookSettings,
    GradeCategory,
    GradeHistory,
    GradingScale,
    ScoreEntry,
)
from academic.services.gradebook_formula import safe_eval, validate_formula

TWO = Decimal("0.01")
ZERO = Decimal("0.00")
_UNSET = object()


def _decimal(value):
    if value is None:
        return None
    return Decimal(str(value))


# ---------------------------------------------------------------------------
# Formula reference validation (E11/E12)
# ---------------------------------------------------------------------------

def _known_refs(offering, *, include_calculation=False):
    refs = set()
    for comp_id, name in AssessmentComponent.objects.filter(
        course_offering=offering,
    ).values_list("id", "name"):
        refs.add(name)
        refs.add(str(comp_id))
    refs.update(
        GradeCategory.objects.filter(course_offering=offering)
        .values_list("name", flat=True)
    )
    if include_calculation:
        CalculationColumn = apps.get_model("academic", "CalculationColumn")
        refs.update(
            CalculationColumn.objects.filter(offering=offering)
            .values_list("name", flat=True)
        )
    return refs


def validate_overall_formula(offering, formula):
    """Reject an Advanced Formula with unknown references (E11)."""
    return validate_formula(
        formula or "", _known_refs(offering, include_calculation=True),
    )


def validate_calculation_formula(offering, formula):
    """Reject a calculation-column formula with unknown references (E12)."""
    return validate_formula(formula or "", _known_refs(offering))


# ---------------------------------------------------------------------------
# Automatic zeros (E14) + exemptions (E24)
# ---------------------------------------------------------------------------

def _component_due_at(component, assignment_dues):
    if component.due_at:
        return component.due_at
    return assignment_dues.get(component.id)


def _assignment_dues(component_ids):
    """Earliest effective due date per component from linked assignments."""
    Assignment = apps.get_model("academic", "Assignment")
    dues = {}
    rows = Assignment.objects.filter(
        grade_component_id__in=component_ids,
    ).values_list("grade_component_id", "due_at", "cutoff_at")
    for component_id, due_at, cutoff_at in rows:
        effective = cutoff_at or due_at
        if effective is None:
            continue
        if component_id not in dues or effective < dues[component_id]:
            dues[component_id] = effective
    return dues


def apply_automatic_zeros(offering, student=None, *, now=None):
    """Materialise missing ScoreEntries for past-due unsubmitted items.

    No-op unless the offering's gradebook toggle is on. Exempt, excused,
    excluded, graded, late and already-missing entries are untouched, as
    are items with a submitted linked assignment. Returns the number of
    entries created/updated.
    """
    settings_obj = GradebookSettings.objects.filter(
        course_offering=offering,
    ).first()
    if settings_obj is None or not settings_obj.auto_zero_enabled:
        return 0
    now = now or timezone.now()
    components = list(
        AssessmentComponent.objects.filter(course_offering=offering)
    )
    dues = _assignment_dues([c.id for c in components])
    past_due = [
        c for c in components
        if (due := _component_due_at(c, dues)) is not None and due < now
    ]
    if not past_due:
        return 0
    if student is not None:
        students = [student]
    else:
        Enrollment = apps.get_model("academic", "Enrollment")
        students = [
            e.student for e in Enrollment.objects.filter(
                course_offering=offering, status="active",
            ).select_related("student")
        ]
    if not students:
        return 0
    component_ids = [c.id for c in past_due]
    entries = {
        (e.student_id, e.component_id): e
        for e in ScoreEntry.objects.filter(
            student__in=students, component_id__in=component_ids,
        )
    }
    # A submitted linked assignment is not "unsubmitted".
    AssignmentSubmission = apps.get_model("academic", "AssignmentSubmission")
    submitted = set(
        AssignmentSubmission.objects.filter(
            assignment__grade_component_id__in=component_ids,
            student__in=students, status="submitted",
        ).values_list("student_id", "assignment__grade_component_id")
    )
    changed = 0
    for stu in students:
        for component in past_due:
            if (stu.id, component.id) in submitted:
                continue
            entry = entries.get((stu.id, component.id))
            if entry is not None:
                if entry.status in ("exempt", "excused", "graded", "late",
                                    "missing") or entry.is_excluded \
                        or entry.earned_score is not None:
                    continue
                old_status = entry.status
                entry.status = "missing"
                entry.earned_score = ZERO
                entry.save(update_fields=["status", "earned_score",
                                          "updated_at"])
                log_grade_change(entry, "auto_zero", old_status=old_status,
                                 reason="Automatic zero: past due, "
                                        "no submission.")
                changed += 1
            else:
                entry = ScoreEntry.objects.create(
                    student=stu, component=component,
                    earned_score=ZERO, status="missing", is_posted=True,
                )
                log_grade_change(entry, "auto_zero",
                                 reason="Automatic zero: past due, "
                                        "no submission.")
                changed += 1
    return changed


# ---------------------------------------------------------------------------
# Item / category aggregation
# ---------------------------------------------------------------------------

def _item_node(component, entry, *, student_view=False):
    unposted = bool(
        student_view and entry is not None and not entry.is_posted
    )
    excluded = bool(
        unposted
        or (entry is not None
            and (entry.is_excluded or entry.status in ("excused", "exempt")))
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
        "category_id": component.category_id,
        "due_at": component.due_at.isoformat() if component.due_at else None,
        "status": entry.status if entry is not None else "pending",
        "is_posted": bool(entry.is_posted) if entry is not None else False,
        "score_id": entry.id if entry is not None else None,
        "is_overridden": bool(entry and entry.is_overridden),
        "is_locked": bool(entry and entry.is_locked),
        # C6: SCORM columns identify themselves; the entry notes carry
        # the completion/success status from the last commit.
        "source": "scorm" if getattr(component, "scorm_package_id", None) else None,
        "scorm_package_id": getattr(component, "scorm_package_id", None),
        "notes": entry.notes if entry is not None else "",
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
    """The course's grading scale, with bands prefetched, or None.

    When the course has no scale attached, the institution's
    ``is_default`` scale is the fallback (E13/9-partial).
    """
    scale_id = offering.course.grading_scale_id
    if scale_id:
        return (
            GradingScale.objects.filter(pk=scale_id)
            .prefetch_related("grade_points")
            .first()
        )
    institution_id = getattr(offering.course, "institution_id", None)
    if not institution_id:
        return None
    return (
        GradingScale.objects.filter(
            institution_id=institution_id, is_default=True,
        )
        .prefetch_related("grade_points")
        .order_by("id")
        .first()
    )


def hidden_category_ids(offering_id=None):
    """Hidden category ids plus all their descendants (E10)."""
    qs = GradeCategory.objects.all()
    if offering_id:
        qs = qs.filter(course_offering_id=offering_id)
    rows = list(qs.values_list("id", "parent_id", "hidden"))
    hidden = {cid for cid, _parent, is_hidden in rows if is_hidden}
    changed = True
    while changed:
        changed = False
        for cid, parent_id, _is_hidden in rows:
            if cid not in hidden and parent_id in hidden:
                hidden.add(cid)
                changed = True
    return hidden


def load_gradebook_data(offering, student_ids=None):
    """Prefetch everything calculate_student needs for an offering."""
    settings_obj, _ = GradebookSettings.objects.get_or_create(
        course_offering=offering,
    )
    CalculationColumn = apps.get_model("academic", "CalculationColumn")
    data = {
        "settings": settings_obj,
        "categories": list(
            GradeCategory.objects.filter(course_offering=offering)
            .order_by("order", "id")
        ),
        "components": list(
            AssessmentComponent.objects.filter(course_offering=offering)
            .order_by("order", "id")
        ),
        "calculation_columns": list(
            CalculationColumn.objects.filter(offering=offering)
            .order_by("name", "id")
        ),
        "entries_by_student": None,
    }
    if student_ids is not None:
        by_student = {sid: {} for sid in student_ids}
        for entry in ScoreEntry.objects.filter(
            student_id__in=student_ids, component__course_offering=offering,
        ):
            by_student.setdefault(entry.student_id, {})[entry.component_id] = entry
        data["entries_by_student"] = by_student
    return data


def _formula_values(item_nodes, category_nodes, calculation_values):
    """Reference → ratio map for formula evaluation.

    Empty/excluded/unposted (student view) items and empty categories
    resolve to an explicit 0; unknown references are not in the map and
    therefore raise in safe_eval rather than silently counting as 0.
    """
    values = {}
    for node in item_nodes:
        ratio = float(node["percentage"] / Decimal("100")) \
            if node["percentage"] is not None else 0.0
        values[node["name"]] = ratio
        values[str(node["id"])] = ratio
    for node in category_nodes:
        ratio = float(node["percentage"] / Decimal("100")) \
            if node["percentage"] is not None else 0.0
        # An item and a category sharing a name: the item wins (it was
        # inserted first); categories are still reachable when unique.
        values.setdefault(node["name"], ratio)
    for name, value in calculation_values.items():
        values.setdefault(name, value if value is not None else 0.0)
    return values


def calculate_student(offering, student, scale=_UNSET, *,
                      student_view=False, data=None):
    """Calculate one student's gradebook tree with categories and flags.

    Pass `scale` (from `grading_scale_for`) to reuse one loaded scale
    across many students, and `data` (from `load_gradebook_data`) to
    reuse prefetched components/categories/entries. ``student_view``
    applies post-grades gating to the total (unposted grades excluded).
    """
    if data is None:
        # Automatic zeros materialise before entries are read so the
        # total, grid and report all see the missing entries.
        apply_automatic_zeros(offering, student)
        data = load_gradebook_data(offering, student_ids=[student.id])
    settings_obj = data["settings"]
    categories = data["categories"]
    components = data["components"]
    entries = (data["entries_by_student"] or {}).get(student.id, {})

    child_categories = {}
    for category in categories:
        child_categories.setdefault(category.parent_id, []).append(category)
    category_components = {}
    for component in components:
        category_components.setdefault(component.category_id, []).append(component)

    item_nodes = []
    category_nodes = []

    def build_category(category):
        nodes = [build_category(child) for child in child_categories.get(category.id, [])]
        nodes += [
            _item_node(component, entries.get(component.id),
                       student_view=student_view)
            for component in category_components.get(category.id, [])
        ]
        result = _aggregate(
            nodes, category.aggregation, category.keep_highest,
            category.drop_lowest, category.aggregate_only_graded,
        )
        node = {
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
        category_nodes.append(node)
        return node

    root_nodes = [build_category(c) for c in child_categories.get(None, [])]
    root_item_nodes = [
        _item_node(component, entries.get(component.id),
                   student_view=student_view)
        for component in category_components.get(None, [])
    ]
    root_nodes += root_item_nodes

    def collect_items(nodes):
        for node in nodes:
            if node["kind"] == "item":
                item_nodes.append(node)
            elif node["kind"] == "category":
                collect_items(node["children"])

    collect_items(root_nodes)

    # ── Calculated columns (E12) ─────────────────────────────────────
    has_any_entry = bool(entries)
    base_values = _formula_values(item_nodes, category_nodes, {})
    calculation_info = []
    calculation_values = {}
    calc_nodes = []
    for column in data["calculation_columns"]:
        value = None
        error = None
        if has_any_entry:
            try:
                value = safe_eval(column.formula, base_values)
            except ValidationError as exc:
                error = "; ".join(exc.messages)
        calculation_values[column.name] = value
        percentage = (
            (Decimal(str(value)) * Decimal("100")).quantize(
                TWO, rounding=ROUND_HALF_UP)
            if value is not None else None
        )
        calculation_info.append({
            "id": column.id,
            "name": column.name,
            "formula": column.formula,
            "is_published": column.is_published,
            "weight": Decimal(str(column.weight or 0)),
            "value": value,
            "percentage": percentage,
            "error": error,
        })
        calc_nodes.append({
            "kind": "calculation",
            "id": column.id,
            "name": column.name,
            "score": percentage if percentage is not None else ZERO,
            "max_score": Decimal("100"),
            "weight": Decimal(str(column.weight or 0)),
            "percentage": percentage,
            "empty": value is None,
            "excluded": not column.is_published,
            "extra_credit": False,
            "hidden": False,
            "is_published": column.is_published,
            "error": error,
        })

    # Published calculation columns join the root aggregation; unpublished
    # ones are appended to the breakdown for staff display only and are
    # excluded from every total.
    published_calc = [n for n in calc_nodes if n["is_published"]]
    unpublished_calc = [n for n in calc_nodes if not n["is_published"]]
    root = _aggregate(root_nodes + published_calc, settings_obj.aggregation)

    mode = getattr(offering, "overall_grade_mode", "weighted") or "weighted"
    total = root["percentage"]
    counted = root["counted"]
    points_earned = None
    points_possible = None
    formula_error = None

    if mode == "points":
        earned_total = ZERO
        possible_total = ZERO
        counted = 0
        for node in item_nodes:
            if node["excluded"] or node["empty"]:
                continue
            earned_total += node["score"]
            if not node["extra_credit"]:
                possible_total += node["max_score"]
            counted += 1
        for node in published_calc:
            if node["empty"] or node["weight"] <= 0:
                continue
            earned_total += node["score"]
            possible_total += node["max_score"]
            counted += 1
        points_earned = earned_total
        points_possible = possible_total
        total = (
            (earned_total / possible_total * Decimal("100")).quantize(
                TWO, rounding=ROUND_HALF_UP)
            if possible_total > 0 else ZERO
        )
    elif mode == "advanced":
        formula = (getattr(offering, "overall_grade_formula", "") or "").strip()
        if not formula:
            formula_error = "Advanced formula mode has no formula."
        else:
            values = _formula_values(
                item_nodes, category_nodes, calculation_values,
            )
            try:
                result = safe_eval(formula, values)
                total = (Decimal(str(result)) * Decimal("100")).quantize(
                    TWO, rounding=ROUND_HALF_UP)
            except ValidationError as exc:
                # Never crash a report on a stale formula (e.g. a renamed
                # item): fall back to the weighted total and flag it.
                formula_error = "; ".join(exc.messages)

    if scale is _UNSET:
        scale = grading_scale_for(offering)
    band = scale.grade_for_percentage(total) if scale else None
    return {
        "offering": offering.id,
        "student": student.id,
        "aggregation": settings_obj.aggregation,
        "overall_grade_mode": mode,
        "overall_grade_formula": getattr(
            offering, "overall_grade_formula", "") or "",
        "auto_zero_enabled": settings_obj.auto_zero_enabled,
        "formula_error": formula_error,
        "total": total,
        "percentage": total,
        "points_earned": points_earned,
        "points_possible": points_possible,
        "letter_grade": band.letter_grade if band else None,
        "grade_point": str(band.grade_point) if band else None,
        "grading_scale_name": scale.name if scale else None,
        "counted": counted,
        "calculation_columns": calculation_info,
        "breakdown": root_nodes + calc_nodes,
    }


def calculation_value_for_student(column, student):
    """One calculation column's value for a student (E12).

    Raises ValidationError when the formula references a name/id that no
    longer resolves in the offering — never a silent 0.
    """
    column.clean()
    result = calculate_student(column.offering, student)
    for info in result["calculation_columns"]:
        if info["id"] == column.id:
            if info["error"]:
                raise ValidationError(info["error"])
            return info["value"]
    return None


def _student_node(node, hidden_category_id_set):
    if node.get("hidden") or node.get("excluded"):
        return None
    if node["kind"] == "category":
        if node["id"] in hidden_category_id_set:
            return None
        children = [
            child for child in (
                _student_node(c, hidden_category_id_set)
                for c in node["children"]
            ) if child
        ]
        return {
            "kind": "category",
            "id": node["id"],
            "name": node["name"],
            "percentage": node["percentage"],
            "children": children,
        }
    if node["kind"] == "calculation":
        if not node.get("is_published"):
            return None
        return {
            "kind": "calculation",
            "id": node["id"],
            "name": node["name"],
            "percentage": node["percentage"],
        }
    # Item: hidden items, items in hidden categories and unposted grades
    # never reach a student (E10/E17).
    if node.get("category_id") in hidden_category_id_set:
        return None
    if not node.get("is_posted") and node.get("score_id") is not None:
        return None
    return {
        "kind": "item",
        "id": node["id"],
        "name": node["name"],
        "percentage": node["percentage"],
        "status": node["status"],
        "source": node.get("source"),
        "notes": node.get("notes", ""),
    }


def report_for_student(offering, student):
    """Student-facing report.

    Hidden items/categories and excluded grades are removed from the
    breakdown (hidden grades still count in the total); unposted grades
    are removed and excluded from the total; unpublished calculation
    columns are hidden and excluded.
    """
    result = calculate_student(offering, student, student_view=True)
    hidden_cats = hidden_category_ids(offering.id)
    visible = [
        node for node in (
            _student_node(n, hidden_cats) for n in result["breakdown"]
        ) if node
    ]
    return {
        "offering": offering.id,
        "student": student.id,
        "aggregation": result["aggregation"],
        "overall_grade_mode": result["overall_grade_mode"],
        "auto_zero_enabled": result["auto_zero_enabled"],
        "total": result["total"],
        "points_earned": result["points_earned"],
        "points_possible": result["points_possible"],
        "letter_grade": result["letter_grade"],
        "grade_point": result["grade_point"],
        "grading_scale_name": result["grading_scale_name"],
        "calculation_columns": [
            info for info in result["calculation_columns"]
            if info["is_published"]
        ],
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
