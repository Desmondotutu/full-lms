"""
Offline CSV gradebook sync (suggested-feature 4.1).

Two-way utility for grading in spreadsheet tools:

1. ``export_gradebook_csv`` — roster × assessment matrix formatted for
   Excel/Google Sheets (one row per student, one column per component).
2. ``diff_gradebook_csv`` — parse an uploaded filled-in spreadsheet and
   return a per-cell diff against current scores. Nothing is committed; the
   caller reviews the diff and then commits selected cells via
   ``apply_gradebook_csv`` (or the existing bulk_scores endpoint).
"""
from __future__ import annotations

import csv
import io
import logging
from dataclasses import dataclass, field

from django.db import transaction

from academic.models import AssessmentComponent, CourseOffering, ScoreEntry

logger = logging.getLogger(__name__)

#: Canonical column order: identity columns then one column per component.
IDENTITY_COLUMNS = ["student_id", "email", "student_name"]


@dataclass
class CsvDiffCell:
    student_id: int
    student_name: str
    component_id: int
    component_name: str
    current_score: str | None
    new_score: str
    action: str  # "update" | "create"


@dataclass
class CsvDiffResult:
    rows: int = 0
    updates: int = 0
    creates: int = 0
    skipped: int = 0
    cells: list[CsvDiffCell] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def export_gradebook_csv(*, offering: CourseOffering) -> str:
    """Render the grading matrix as CSV text (UTF-8, Excel-friendly)."""
    components = list(
        AssessmentComponent.objects.filter(course_offering=offering).order_by("order")
    )
    from accounts.models import CustomUser
    from academic.models import Enrollment

    students = (
        Enrollment.objects.filter(
            course_offering=offering, status__in=("active", "completed")
        )
        .select_related("student")
        .order_by("student__last_name", "student__first_name")
    )

    entries = {
        (e.student_id, e.component_id): e
        for e in ScoreEntry.objects.filter(component__course_offering=offering)
    }

    buf = io.StringIO()
    writer = csv.writer(buf)
    header = IDENTITY_COLUMNS + [
        f"{c.name} (max {c.max_score}) [id={c.id}]" for c in components
    ]
    writer.writerow(header)

    for enrollment in students:
        student = enrollment.student
        row = [
            student.id,
            student.email,
            student.get_full_name(),
        ]
        for c in components:
            entry = entries.get((student.id, c.id))
            if entry is not None and entry.status in ("exempt", "excused"):
                # Exemptions round-trip through CSV as text markers (E24).
                row.append(entry.status)
            elif entry is None or entry.earned_score is None:
                row.append("")
            else:
                row.append(str(entry.earned_score))
        writer.writerow(row)

    return buf.getvalue()


def _parse_number(raw: str) -> str | None:
    """Return the cleaned cell, or None for blank cells.

    ``exempt``/``excused`` markers are returned as-is so the diff/apply
    path can set the exemption status (E24); ``-``/``na`` mean blank.
    """
    cleaned = (raw or "").strip()
    if not cleaned or cleaned.lower() in ("-", "na", "n/a"):
        return None
    if cleaned.lower() in ("excused", "exempt"):
        return cleaned.lower()
    return cleaned


def diff_gradebook_csv(
    *, offering: CourseOffering, csv_text: str
) -> CsvDiffResult:
    """Diff an uploaded matrix against current scores without committing."""
    components = {
        c.id: c
        for c in AssessmentComponent.objects.filter(course_offering=offering)
    }

    entries = {
        (e.student_id, e.component_id): e
        for e in ScoreEntry.objects.filter(component__course_offering=offering)
    }

    reader = csv.DictReader(io.StringIO(csv_text))
    result = CsvDiffResult()

    # Column headers carry component ids as "[id=N]"; map header → component.
    header_to_component: dict[str, AssessmentComponent] = {}
    for header in reader.fieldnames or []:
        if header in IDENTITY_COLUMNS or "[id=" not in header:
            continue
        try:
            comp_id = int(header.rsplit("[id=", 1)[1].rstrip("]"))
        except (ValueError, IndexError):
            continue
        if comp_id in components:
            header_to_component[header] = components[comp_id]

    if not header_to_component:
        result.errors.append(
            "No recognizable component columns. Upload the spreadsheet "
            "produced by the gradebook CSV export (columns include [id=N])."
        )
        return result

    for row in reader:
        result.rows += 1
        raw_id = (row.get("student_id") or "").strip()
        if not raw_id:
            result.skipped += 1
            result.errors.append(f"Row {result.rows}: missing student_id — skipped.")
            continue
        try:
            student_id = int(raw_id)
        except ValueError:
            result.skipped += 1
            result.errors.append(
                f"Row {result.rows}: student_id '{raw_id}' is not numeric — skipped."
            )
            continue

        student_name = (row.get("student_name") or "").strip()
        for header, component in header_to_component.items():
            new_raw = _parse_number(row.get(header, ""))
            if new_raw is None:
                continue  # blank cells never overwrite
            key = (student_id, component.id)
            existing = entries.get(key)
            if existing is not None and existing.status in ("exempt", "excused"):
                current = existing.status
            else:
                current = (
                    str(existing.earned_score)
                    if existing is not None and existing.earned_score is not None
                    else None
                )
            if current == new_raw:
                continue  # unchanged cell
            result.cells.append(
                CsvDiffCell(
                    student_id=student_id,
                    student_name=student_name,
                    component_id=component.id,
                    component_name=component.name,
                    current_score=current,
                    new_score=new_raw,
                    action="update" if existing else "create",
                )
            )
            if existing:
                result.updates += 1
            else:
                result.creates += 1

    return result


@dataclass
class CsvApplyResult:
    applied: int = 0
    rejected: int = 0
    errors: list[str] = field(default_factory=list)


def apply_gradebook_csv(
    *, offering: CourseOffering, cells: list[dict], actor
) -> CsvApplyResult:
    """Commit reviewed cells: [{student_id, component_id, earned_score}, ...].

    Validates each score against the component's max_score and writes via
    update_or_create with graded_by/graded_at, mirroring bulk_scores.
    """
    from decimal import Decimal, InvalidOperation
    from django.utils import timezone

    result = CsvApplyResult()
    components = {
        c.id: c
        for c in AssessmentComponent.objects.filter(course_offering=offering)
    }

    with transaction.atomic():
        for cell in cells:
            sid = cell.get("student_id")
            cid = cell.get("component_id")
            raw = cell.get("earned_score")
            component = components.get(cid)
            if component is None:
                result.rejected += 1
                result.errors.append(
                    f"Component {cid} does not belong to this offering."
                )
                continue
            if isinstance(raw, str) and raw.strip().lower() in (
                "exempt", "excused",
            ):
                # Exemption markers set status and clear the score (E24).
                ScoreEntry.objects.update_or_create(
                    student_id=sid,
                    component_id=cid,
                    defaults={
                        "earned_score": None,
                        "status": raw.strip().lower(),
                        "graded_by": actor,
                        "graded_at": timezone.now(),
                    },
                )
                result.applied += 1
                continue
            try:
                earned = Decimal(str(raw))
            except (InvalidOperation, TypeError):
                result.rejected += 1
                result.errors.append(
                    f"Score '{raw}' for student {sid} is not numeric."
                )
                continue
            if earned < 0 or earned > component.max_score:
                result.rejected += 1
                result.errors.append(
                    f"Score {earned} out of range (max {component.max_score}) "
                    f"for student {sid}."
                )
                continue

            entry, _ = ScoreEntry.objects.update_or_create(
                student_id=sid,
                component_id=cid,
                defaults={
                    "earned_score": earned,
                    "status": "graded",
                    "graded_by": actor,
                    "graded_at": timezone.now(),
                },
            )
            result.applied += 1

    return result