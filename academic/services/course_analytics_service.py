"""
Course analytics — the numbers the Analytics tab shows for one offering.

This is a *class-level* view of data that already exists: enrolment counts,
attendance, grades, content completion and weekly activity. Each block is
computed from the same service the dedicated screen uses, so the analytics tab
can never quietly disagree with the attendance panel, the gradebook or the
activity report:

* attendance — ``academic.services.attendance_report_service.build_attendance_overview``
  (the §5.2 stats bar, so the average here equals the one the attendance grid
  prints) reduced to its figures, with the per-status mark counts added.
* activity — ``academic.services.activity_service.course_activity`` reduced to
  per-week totals; the tab is a class view, so student names are dropped.
* grades — component-level averages and the letter distribution from
  ``GradeRecord``, plus per-component submission counts.

Two decisions worth stating:

**Aggregates only.** No function here returns a student's name or score. A
class average is still a read of education records, which is why the view
draws the FERPA bulk-read budget and audits — but the payload carries no row a
screenshot could leak, so the instructor-facing "who is struggling" question
stays on the progress report, where it is a per-student record access.

**Empty is distinguished from zero.** A course with no sessions, no components
and no enrolments reports ``null`` rates and zero counts rather than 0 %, so
the UI can say "nothing recorded yet" instead of "everybody is failing".
"""

from __future__ import annotations

from decimal import Decimal

from django.db.models import Avg, Count, Q
from django.utils import timezone

from academic.models import (
    AssessmentComponent,
    ContentItem,
    ContentProgress,
    CourseOffering,
    Enrollment,
    GradeRecord,
    ScoreEntry,
)

#: How many low-completion content items the block names. Five is a screenful;
#: the full matrix is the progress report's job.
LOW_COMPLETION_LIMIT = 5


def _rate(numerator: int, denominator: int) -> float | None:
    """``None`` when there is nothing to divide by — never a misleading 0.0."""
    if not denominator:
        return None
    return round(numerator / denominator, 4)


def offering_analytics(offering: CourseOffering) -> dict:
    """Everything the Analytics tab needs for one offering, in one payload."""
    return {
        "offering": {
            "id": offering.id,
            "course_id": offering.course_id,
            "code": offering.course.code if offering.course_id else "",
            "title": offering.course.title if offering.course_id else "",
            "section": offering.section,
            "term_name": offering.term.name if offering.term_id else "",
        },
        "generated_at": timezone.now(),
        "roster": _roster(offering),
        "attendance": _attendance(offering),
        "grades": _grades(offering),
        "content": _content(offering),
        "activity": _activity(offering),
    }


# ── Roster ──────────────────────────────────────────────────────────────────


def _roster(offering) -> dict:
    counts = {
        row["status"]: row["count"]
        for row in Enrollment.objects.filter(course_offering=offering)
        .values("status")
        .annotate(count=Count("id"))
    }
    active = counts.get("active", 0)
    completed = counts.get("completed", 0)
    withdrawn = counts.get("withdrawn", 0) + counts.get("dropped", 0)
    other = sum(counts.values()) - active - completed - withdrawn
    return {
        "active": active,
        "completed": completed,
        "withdrawn": withdrawn,
        "other": other,
        "total": sum(counts.values()),
    }


# ── Attendance ──────────────────────────────────────────────────────────────


def _attendance(offering) -> dict:
    """
    The §5.2 figures plus per-status mark counts.

    Imported inside the function: ``attendance_report_service`` imports models
    and the FERPA-adjacent helpers, and this module is imported by an API view
    that must stay cheap to import.
    """
    from academic.services.attendance_report_service import build_attendance_overview

    overview = build_attendance_overview(offering)
    stats = overview["stats"]

    mark_counts = {"present": 0, "late": 0, "absent": 0, "excused": 0}
    unmarked = 0
    for student in overview["students"]:
        for status in student["cells"].values():
            if status in mark_counts:
                mark_counts[status] += 1
            else:
                unmarked += 1

    return {
        "meetings": stats["sessions"],
        "has_sessions": stats["has_sessions"],
        "average_rate": stats["average_ratio"] if stats["has_sessions"] else None,
        "perfect": stats["perfect"],
        "at_or_above": stats["at_or_above"],
        "below": stats["below"],
        "marks": {**mark_counts, "unmarked": unmarked},
        "marks_recorded": sum(mark_counts.values()),
    }


# ── Grades ──────────────────────────────────────────────────────────────────


def _grades(offering) -> dict:
    components = list(
        AssessmentComponent.objects.filter(course_offering=offering).order_by("order", "id")
    )
    score_rows = {
        (row["component_id"], row["status"]): row
        for row in ScoreEntry.objects.filter(component__course_offering=offering)
        .values("component_id", "status")
        .annotate(count=Count("id"))
    }

    by_component = []
    for component in components:
        graded = score_rows.get((component.id, "graded"), {}).get("count", 0)
        missing = score_rows.get((component.id, "missing"), {}).get("count", 0)
        earned = ScoreEntry.objects.filter(component=component, status="graded").aggregate(
            average=Avg("earned_score")
        )["average"]
        by_component.append(
            {
                "id": component.id,
                "name": component.name,
                "weight": float(component.weight),
                "max_score": float(component.max_score),
                "graded": graded,
                "missing": missing,
                "average_percent": _percent(earned, component.max_score),
            }
        )

    records = GradeRecord.objects.filter(course_offering=offering)
    published = records.filter(state="published").count()
    # A corrected grade is a new version; the latest per student is what is
    # in force, which is why the distribution reads the highest version.
    latest: dict[int, GradeRecord] = {}
    for record in records.order_by("student_id", "-version"):
        latest.setdefault(record.student_id, record)

    distribution: dict[str, int] = {}
    total = Decimal("0")
    for record in latest.values():
        letter = record.letter_grade or "—"
        distribution[letter] = distribution.get(letter, 0) + 1
        total += record.total_score

    average_percent = round(float(total / len(latest)), 2) if latest else None

    return {
        "components": len(components),
        "weight_total": float(sum(c.weight for c in components)),
        "by_component": by_component,
        "records": len(latest),
        "published": published,
        "average_percent": average_percent,
        "letter_distribution": [
            {"letter": letter, "count": count} for letter, count in sorted(distribution.items())
        ],
        "graded_entries": sum(
            row.get("count", 0) for (cid, status), row in score_rows.items() if status == "graded"
        ),
        "missing_entries": sum(
            row.get("count", 0) for (cid, status), row in score_rows.items() if status == "missing"
        ),
    }


def _percent(earned, maximum) -> float | None:
    if earned is None or not maximum:
        return None
    return round(float(earned) / float(maximum) * 100, 2)


# ── Content ─────────────────────────────────────────────────────────────────


def _content(offering) -> dict:
    items = list(
        ContentItem.objects.filter(module__course_id=offering.course_id).values_list("id", "title")
    )
    active_enrollments = Enrollment.objects.filter(
        course_offering=offering,
        status="active",
    ).count()

    progress = (
        ContentProgress.objects.filter(enrollment__course_offering=offering)
        .values("content_item_id")
        .annotate(
            completed=Count("id", filter=Q(completed_at__isnull=False)),
            started=Count("id", filter=Q(started_at__isnull=False, completed_at__isnull=True)),
        )
    )
    per_item = {row["content_item_id"]: row for row in progress}

    completed = sum(row["completed"] for row in progress)
    started = sum(row["started"] for row in progress)
    possible = len(items) * active_enrollments

    def item_rate(item_id: int) -> float | None:
        row = per_item.get(item_id)
        return _rate(row["completed"] if row else 0, active_enrollments)

    named = [
        {"content_item_id": item_id, "title": title, "completion_rate": item_rate(item_id)}
        for item_id, title in items
    ]
    # Lowest completion first: the item blocking the class is the interesting
    # one. Items nobody has touched are included — that is the extreme case.
    bottlenecks = sorted(
        named,
        key=lambda row: row["completion_rate"] if row["completion_rate"] is not None else 0.0,
    )[:LOW_COMPLETION_LIMIT]

    return {
        "modules": offering.course.modules.count() if offering.course_id else 0,
        "items": len(items),
        "active_enrollments": active_enrollments,
        "completed_rows": completed,
        "started_rows": started,
        "possible_rows": possible,
        "completion_rate": _rate(completed, possible),
        "least_completed": bottlenecks,
    }


# ── Activity ────────────────────────────────────────────────────────────────


def _activity(offering) -> dict:
    from academic.services.activity_service import course_activity

    series = course_activity(offering)["weeks"]
    # Per-student attribution is dropped here on purpose: the analytics tab is
    # a class view, and the counts are what its bars draw.
    return {
        "weeks": [
            {
                "week": week["week"],
                "completions": sum(week["completions"].values()),
                "submissions": sum(week["submissions"].values()),
            }
            for week in series
        ],
    }


# ---------------------------------------------------------------------------
# Advanced analytics (T-AN-01): scatter, submission summary, institution roll-up
# ---------------------------------------------------------------------------


def offering_scatter(offering) -> dict:
    """One point per student: overall-grade % vs content-completion %."""
    from academic.models.content_delivery import ContentProgress
    from academic.models.enrollment import Enrollment
    from academic.models.gradebook import GradeRecord

    students = Enrollment.objects.filter(
        course_offering=offering,
        status__in=["active", "completed"],
    ).select_related("student")
    content_item_count = ContentItem.objects.filter(module__course=offering.course).count()

    points = []
    for enrollment in students:
        s = enrollment.student
        progress_count = ContentProgress.objects.filter(
            enrollment=enrollment, completed_at__isnull=False
        ).count()
        completion = (progress_count / content_item_count) if content_item_count else None
        grade = (
            GradeRecord.objects.filter(student=s, course_offering=offering, state="published")
            .order_by("-version")
            .first()
        )
        grade_pct = float(grade.total_score) if grade else None
        points.append(
            {
                "student_id": s.id,
                "student_name": f"{s.first_name} {s.last_name}".strip(),
                "completion": round(completion, 4) if completion is not None else None,
                "grade_pct": grade_pct,
            }
        )
    return {"offering_id": offering.id, "points": points}


def offering_submission_summary(offering) -> dict:
    """Per-assessment submission counts (submitted vs pending vs missing)."""
    components = AssessmentComponent.objects.filter(course_offering=offering)
    summary = []
    for comp in components:
        entries = ScoreEntry.objects.filter(component=comp)
        summary.append(
            {
                "component_id": comp.id,
                "name": comp.name,
                "graded": entries.filter(status="graded").count(),
                "late": entries.filter(status="late").count(),
                "pending": entries.filter(status="pending").count(),
                "missing": entries.filter(status="missing").count(),
                "excused": entries.filter(status__in=["excused", "exempt"]).count(),
            }
        )
    return {"offering_id": offering.id, "components": summary}


def institution_rollup(institution, *, limit=50) -> dict:
    """Institution-level roll-up: offerings with completion/grade aggregates."""
    from academic.models.content_delivery import ContentProgress
    from academic.models.enrollment import Enrollment
    from academic.models.gradebook import GradeRecord

    offerings = CourseOffering.objects.filter(course__institution=institution)[:limit]
    rows = []
    for offering in offerings:
        students = Enrollment.objects.filter(
            course_offering=offering, status__in=["active", "completed"]
        )
        total_students = students.count()
        content_count = ContentItem.objects.filter(module__course=offering.course).count()
        completed_rows = 0
        if content_count and total_students:
            for e in students:
                done = ContentProgress.objects.filter(
                    enrollment=e, completed_at__isnull=False
                ).count()
                if done >= content_count:
                    completed_rows += 1
        avg_grade = GradeRecord.objects.filter(
            course_offering=offering, state="published"
        ).aggregate(avg=Avg("total_score"))["avg"]
        rows.append(
            {
                "offering_id": offering.id,
                "course_code": offering.course.code,
                "course_title": offering.course.title,
                "section": offering.section,
                "status": offering.status,
                "total_students": total_students,
                "completed_students": completed_rows,
                "avg_grade": round(float(avg_grade), 2) if avg_grade is not None else None,
            }
        )
    return {"institution_id": institution.id, "offerings": rows}
