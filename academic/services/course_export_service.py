"""
Course export / archive (T-BB-12).

- ``scope="content"``: content-only export — module tree + content items +
  assessment components (structure, not student data).
- ``scope="archive"``: content + data — adds enrollments, score entries and
  published grade records as a data snapshot.

Both produce a deterministic JSON document (and a ZIP for archive). The
export is read-only and audited.
"""

from __future__ import annotations

import io
import json
import zipfile
from datetime import UTC, datetime

from academic.models import (
    AssessmentComponent,
    Course,
    CourseModule,
    Enrollment,
    GradeRecord,
    ScoreEntry,
)


def _serialize_datetime(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def _module_tree(course: Course) -> list:
    def node(module):
        items = []
        for item in module.content_items.order_by("order"):
            items.append(
                {
                    "id": item.id,
                    "title": item.title,
                    "content_type": item.content_type,
                    "order": item.order,
                    "is_published": item.is_published,
                    "is_formative": item.is_formative,
                    "duration_minutes": item.duration_minutes,
                    "activity_reference": item.activity_reference,
                    "release_at": _serialize_datetime(item.release_at),
                    "hide_at": _serialize_datetime(item.hide_at),
                    "body": item.body,
                    "external_url": item.external_url,
                    "video_url": item.video_url,
                    "document": item.document.name if item.document else None,
                }
            )
        return {
            "id": module.id,
            "title": module.title,
            "description": module.description,
            "order": module.order,
            "is_required": module.is_required,
            "is_published": module.is_published,
            "release_at": _serialize_datetime(module.release_at),
            "hide_at": _serialize_datetime(module.hide_at),
            "children": [node(c) for c in module.children.order_by("order")],
            "content_items": items,
        }

    return [
        node(m)
        for m in CourseModule.objects.filter(course=course, parent__isnull=True).order_by("order")
    ]


def _assessment_components(course: Course) -> list:
    offering_ids = list(course.offerings.values_list("id", flat=True))
    comps = AssessmentComponent.objects.filter(course_offering_id__in=offering_ids).order_by(
        "course_offering_id", "order"
    )
    out = []
    for c in comps:
        out.append(
            {
                "id": c.id,
                "name": c.name,
                "description": c.description,
                "max_score": str(c.max_score),
                "weight": str(c.weight),
                "order": c.order,
                "is_offline": c.is_offline,
                "offering_id": c.course_offering_id,
            }
        )
    return out


def _course_data(course: Course) -> dict:
    """Enrollments, scores and published grade records."""
    offering_ids = list(course.offerings.values_list("id", flat=True))
    enrollments = Enrollment.objects.filter(course_offering_id__in=offering_ids).values(
        "id",
        "student__email",
        "course_offering_id",
        "status",
        "enrolled_at",
    )
    scores = ScoreEntry.objects.filter(component__course_offering_id__in=offering_ids).values(
        "id",
        "student__email",
        "component__name",
        "earned_score",
        "status",
        "graded_at",
    )
    records = GradeRecord.objects.filter(course_offering_id__in=offering_ids).values(
        "id",
        "student__email",
        "course_offering_id",
        "total_score",
        "letter_grade",
        "state",
        "version",
        "published_at",
    )
    return {
        "enrollments": list(enrollments),
        "score_entries": list(scores),
        "grade_records": list(records),
    }


def export_course(course: Course, *, scope: str = "content") -> dict:
    """Return the course export document."""
    if scope not in ("content", "archive"):
        raise ValueError("scope must be 'content' or 'archive'.")

    document = {
        "export_version": "1.0",
        "generated_at": datetime.now(UTC).isoformat(),
        "course": {
            "id": course.id,
            "code": course.code,
            "title": course.title,
            "description": course.description,
            "credits": course.credits,
            "level": course.level,
            "learning_objectives": course.learning_objectives,
            "program": getattr(course.program, "code", None),
            "institution": course.institution.short_name,
        },
        "modules": _module_tree(course),
        "assessment_components": _assessment_components(course),
    }
    if scope == "archive":
        document["data"] = _course_data(course)
    return document


def export_course_zip(course: Course, *, scope: str = "archive") -> bytes:
    """Return the course export as a ZIP archive for download."""
    document = export_course(course, scope=scope)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            f"course_{course.code}.json",
            json.dumps(document, indent=2, default=str),
        )
    return buf.getvalue()
