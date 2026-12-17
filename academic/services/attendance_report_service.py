"""
Per-course attendance report — print/export scope matrix §5.1
(docs/lms-upgrade/Unified_System_Upgrade.md, PART V "Transcript &
Attendance Printing/Export").

Implements the matrix row:

    Per-Course Attendance | Student, Instructor, Administrator
                          | PDF, JSON, CSV
                          | Session dates, attendance status,
                            hours attended, absence reasons

Two scopes share one document shape (`aviatolms-attendance/1`):

  * ``scope="offering"`` — one course's full roster. Every active
    enrollee appears with a session-by-session mark matrix. Bulk
    read: there is no single subject, so callers use
    ``guard_record_bulk_export``.
  * ``scope="student"`` — one student's attendance across every
    enrollment they hold. Attributable to one record subject.

"hours attended" is derived from ``AttendanceMeeting.duration_minutes``.
A meeting with no recorded duration contributes no hours, so an
un-set duration can never silently inflate a student's attendance
hours — the document reports both the totals and the number of
sessions that carried no duration, so a reader can see exactly how
much of the figure is estimate-free.

Note the deliberate difference from the *grading* contract in
``attendance_service`` (where late counts as 0.5 of a meeting): here
we report facts, not a score. A late student was in the room, so a
late session counts toward hours attended. The two numbers answer
different questions and are documented as such on every document.
"""

from __future__ import annotations

import csv
import io
from collections import defaultdict
from decimal import Decimal

from django.utils import timezone

from academic.models import (
    AttendanceMeeting,
    AttendancePolicy,
    AttendanceRecord,
    Enrollment,
)
from academic.services.attendance_service import (
    attendance_grade,
    scale_for,
)

DOCUMENT_FORMAT = "aviatolms-attendance/1"

#: Statuses counted as the student being present for the session.
ATTENDED_STATUSES = ("present", "late")

STATUS_ORDER = [code for code, _ in AttendanceRecord.STATUS_CHOICES]


def _hours(minutes: int | None) -> float:
    """Minutes → hours; unknown duration is 0, never a guess."""
    return round((minutes or 0) / 60.0, 2)


def _meeting_columns(offering_id: int) -> list[dict]:
    """Chronological session list for one offering (matrix columns)."""
    return [
        {
            "meeting_id": m.id,
            "date": str(m.meeting_date),
            "topic": m.topic,
            "duration_minutes": m.duration_minutes,
            "hours": _hours(m.duration_minutes),
        }
        for m in AttendanceMeeting.objects.filter(offering_id=offering_id).order_by(
            "meeting_date", "id"
        )
    ]


def _course_hours(columns: list[dict]) -> dict:
    """Scheduled hours + sessions missing a duration, for one course."""
    scheduled = round(sum(c["hours"] for c in columns), 2)
    undated = sum(1 for c in columns if c["duration_minutes"] is None)
    return {
        "scheduled_meetings": len(columns),
        "scheduled_hours": scheduled,
        "meetings_without_duration": undated,
    }


def _summary_from_marks(marks: dict, policy: AttendancePolicy, scale=None) -> dict:
    """Grading-contract roll-up computed from already-loaded marks.

    Mirrors ``attendance_service.attendance_summary`` exactly, but
    without re-querying — a roster export loads every student's
    records once, so per-enrollment queries (2 × N) become 1.

    The offering's attendance settings (§5.3) decide what each status
    is worth and whether excused sessions stay in the denominator; the
    report defaults to the same values as the panel when no settings
    have ever been saved, so the two surfaces cannot disagree about a
    student's figure.
    """
    counts = {code: 0 for code in STATUS_ORDER}
    for record in marks.values():
        counts[record.status] = counts.get(record.status, 0) + 1
    total = sum(counts.values())
    values = policy.value_by_status
    denominator = total if policy.include_excused else total - counts["excused"]
    numerator = sum(Decimal(counts[status]) * values[status] for status in counts)
    ratio = float(numerator / Decimal(denominator)) if denominator > 0 else 0.0
    return {
        "total_meetings": total,
        "present": counts["present"],
        "late": counts["late"],
        "absent": counts["absent"],
        "excused": counts["excused"],
        "attendance_ratio": round(ratio, 4),
        # §5.3.4 — the same figure in the scale the offering chose, so an
        # exported roster reads "B+" where the instructor's panel does.
        "attendance_grade": attendance_grade(scale, ratio * 100),
    }


def _student_rows(
    enrollments,
    columns_by_offering: dict,
    marks_by_enrollment: dict,
    policies_by_offering: dict,
    scales_by_offering: dict,
) -> list[dict]:
    """One report row per enrollment, with its session matrix.

    All attendance rows are pre-loaded (``marks_by_enrollment``), every
    meeting's duration comes from ``columns_by_offering``, every
    offering's attendance values from ``policies_by_offering`` and the
    scale its figures are read against from ``scales_by_offering``, so
    building a 30-student roster costs no further queries.
    """
    rows = []
    for enrollment in enrollments:
        offering = enrollment.course_offering
        columns = columns_by_offering[offering.id]
        marks = marks_by_enrollment.get(enrollment.id, {})
        policy = policies_by_offering.get(offering.id) or AttendancePolicy(
            offering_id=offering.id,
        )
        summary = _summary_from_marks(
            marks,
            policy,
            scales_by_offering.get(offering.id),
        )

        attended_hours = 0.0
        for column in columns:
            record = marks.get(column["meeting_id"])
            if record is not None and record.status in ATTENDED_STATUSES:
                attended_hours += column["hours"]
        summary["attended_hours"] = round(attended_hours, 2)

        sessions = [
            {
                "date": column["date"],
                "topic": column["topic"],
                "status": (
                    marks[column["meeting_id"]].status
                    if column["meeting_id"] in marks
                    else "unmarked"
                ),
                "reason": (
                    marks[column["meeting_id"]].reason if column["meeting_id"] in marks else ""
                ),
                "hours": (
                    column["hours"]
                    if column["meeting_id"] in marks
                    and marks[column["meeting_id"]].status in ATTENDED_STATUSES
                    else 0.0
                ),
            }
            for column in columns
        ]

        student = enrollment.student
        rows.append(
            {
                "student_id": student.id,
                "student_name": student.get_full_name(),
                "email": student.email,
                "staff_id": student.staff_id,
                "enrollment_id": enrollment.id,
                "enrollment_status": enrollment.status,
                "course_code": offering.course.code,
                "course_title": offering.course.title,
                "section": offering.section,
                "term": offering.term.name,
                **_course_hours(columns),
                **summary,
                "attended_hours": round(attended_hours, 2),
                "sessions": sessions,
            }
        )
    return rows


def _offerings_block(rows: list[dict]) -> list[dict]:
    """Course-level roll-up derived from already-built rows."""
    grouped: dict[str, dict] = {}
    for row in rows:
        key = row["course_code"]
        grouped.setdefault(key, {"rows": []})["rows"].append(row)
    block = []
    for course_code, bucket in grouped.items():
        course_rows = bucket["rows"]
        first = course_rows[0]
        block.append(
            {
                "course_code": course_code,
                "course_title": first["course_title"],
                "section": first["section"],
                "term": first["term"],
                "roster_size": len(course_rows),
                "scheduled_meetings": first["scheduled_meetings"],
                "scheduled_hours": first["scheduled_hours"],
                "meetings_without_duration": first["meetings_without_duration"],
                "total_hours_attended": round(sum(r["attended_hours"] for r in course_rows), 2),
            }
        )
    return block


def build_attendance_report(
    *,
    offering=None,
    student=None,
    include_waitlisted=False,
) -> dict:
    """Assemble the §5.1 attendance document.

    Exactly one of ``offering`` / ``student`` scopes the document:
    a course roster (one offering, all enrollees) or one student's
    attendance across their enrollments.

    Waitlisted enrollments are skipped by default — those students
    never sat in a session, so they add empty rows. A **dropped**
    enrollment is kept: its attendance history is exactly what a
    regulatory or disciplinary attendance review asks for.
    """
    if offering is None and student is None:
        raise ValueError("Either offering or student is required.")
    if offering is not None and student is not None:
        raise ValueError("offering and student are mutually exclusive.")

    if offering is not None:
        scope = "offering"
        enrollments = Enrollment.objects.filter(course_offering=offering)
        if not include_waitlisted:
            enrollments = enrollments.exclude(status="waitlisted")
        enrollments = enrollments.select_related(
            "student",
            "course_offering",
            "course_offering__course",
            "course_offering__term",
        ).order_by("student__last_name", "student__first_name")
        subject = None
        subject_id = offering.id
        header = {
            "course_code": offering.course.code,
            "course_title": offering.course.title,
            "section": offering.section,
            "term": offering.term.name,
            "offering_id": offering.id,
        }
    else:
        scope = "student"
        enrollments = (
            Enrollment.objects.filter(student=student)
            .select_related(
                "student",
                "course_offering",
                "course_offering__course",
                "course_offering__term",
            )
            .order_by(
                "course_offering__term__start_date",
                "course_offering__course__code",
            )
        )
        subject = student
        subject_id = student.id
        header = {
            "student_id": student.id,
            "student_name": student.get_full_name(),
            "email": student.email,
        }

    enrollments = list(enrollments)
    offerings = {e.course_offering_id for e in enrollments}
    columns_by_offering = {oid: _meeting_columns(oid) for oid in offerings}
    # One query for the whole document's attendance marks.
    marks_by_enrollment: dict[int, dict] = defaultdict(dict)
    for record in AttendanceRecord.objects.filter(enrollment_id__in=[e.id for e in enrollments]):
        marks_by_enrollment[record.enrollment_id][record.meeting_id] = record
    # …and one for the settings those marks are scored against (§5.3).
    policies_by_offering = {
        policy.offering_id: policy
        for policy in AttendancePolicy.objects.filter(offering_id__in=offerings)
    }
    # …and one for the scale each offering's overall figure is read against
    # (the panel's choice, else the course's own scale). One query per
    # offering — never one per student.
    offerings_by_id = {e.course_offering_id: e.course_offering for e in enrollments}
    scales_by_offering = {
        oid: scale_for(offering, policy=policies_by_offering.get(oid))
        for oid, offering in offerings_by_id.items()
    }
    rows = _student_rows(
        enrollments,
        columns_by_offering,
        marks_by_enrollment,
        policies_by_offering,
        scales_by_offering,
    )

    return {
        "format": DOCUMENT_FORMAT,
        "generated_at": timezone.now().isoformat(),
        "scope": scope,
        "subject_id": subject_id,
        **({"subject_name": subject.get_full_name()} if subject else {}),
        "header": header,
        "report": {
            "students": len(rows),
            "sessions": sum(len(c) for c in columns_by_offering.values()),
            "meetings_without_duration": sum(
                _course_hours(c)["meetings_without_duration"] for c in columns_by_offering.values()
            ),
        },
        "offerings": _offerings_block(rows) if scope == "student" else [],
        "students": rows,
        "grading_contract": (
            "Hours attended counts a session marked 'late' in full "
            "(the student was present). This is intentionally NOT the "
            "gradebook ratio in attendance_service, where late counts "
            "as 0.5 of a meeting: this document reports attendance "
            "facts, not a graded score."
        ),
    }


def _overview_stats(rows: list[dict], sessions: int) -> dict:
    """The §5.2 stats bar, computed from the same figures the grid shows.

    * average      — the mean of every student's overall figure
    * perfect      — students whose figure is full credit (1.0 or better)
    * at_or_above  — students at or above that average (the rest are below)
    * shares       — each count as a whole percent of the class

    With no sessions scheduled every figure is 0 by the grading contract, and
    the buckets would then announce "the whole class is at or above average"
    about an empty term. ``has_sessions`` is false in that case and the counts
    stay zero, so the bar can say nothing rather than something misleading.
    """
    students = len(rows)
    empty = {
        "students": students,
        "sessions": sessions,
        "has_sessions": False,
        "average_ratio": 0.0,
        "perfect": 0,
        "at_or_above": 0,
        "below": 0,
        "perfect_share": 0,
        "at_or_above_share": 0,
        "below_share": 0,
    }
    if students == 0 or sessions == 0:
        return empty

    ratios = [row["attendance_ratio"] for row in rows]
    average = sum(ratios) / students
    perfect = sum(1 for ratio in ratios if ratio >= 1.0)
    at_or_above = sum(1 for ratio in ratios if ratio >= average)
    below = students - at_or_above

    def share(count: int) -> int:
        return round(count * 100 / students)

    return {
        **empty,
        "has_sessions": True,
        "average_ratio": round(average, 4),
        "perfect": perfect,
        "at_or_above": at_or_above,
        "below": below,
        "perfect_share": share(perfect),
        "at_or_above_share": share(at_or_above),
        "below_share": share(below),
    }


def build_attendance_overview(offering) -> dict:
    """§5.2 overall view — the roster matrix and the stats bar in one payload.

    The interactive sibling of the §5.1 document: the same sessions and the
    same figures (the offering's attendance settings, read against its chosen
    grading scale), shaped so one screenful renders from one request instead
    of one request per meeting, and without the bulk-export guard a
    print/download document carries.

    ``cells`` is keyed by meeting id and holds the student's status, or ""
    where the instructor has not marked that session — the grid offers a
    Mark link for exactly those cells.
    """
    columns = _meeting_columns(offering.id)
    enrollments = list(
        Enrollment.objects.filter(course_offering=offering, status="active")
        .select_related("student")
        .order_by("student__last_name", "student__first_name")
    )
    # One query for every mark on the roster.
    marks_by_enrollment: dict[int, dict] = defaultdict(dict)
    for record in AttendanceRecord.objects.filter(enrollment_id__in=[e.id for e in enrollments]):
        marks_by_enrollment[record.enrollment_id][record.meeting_id] = record

    policy = AttendancePolicy.objects.filter(offering=offering).first() or AttendancePolicy(
        offering_id=offering.id
    )
    scale = scale_for(offering, policy=policy)

    rows = []
    for enrollment in enrollments:
        marks = marks_by_enrollment.get(enrollment.id, {})
        rows.append(
            {
                "enrollment_id": enrollment.id,
                "student_id": enrollment.student_id,
                "student_name": enrollment.student.get_full_name(),
                **_summary_from_marks(marks, policy, scale),
                "cells": {
                    str(column["meeting_id"]): (
                        marks[column["meeting_id"]].status if column["meeting_id"] in marks else ""
                    )
                    for column in columns
                },
            }
        )

    return {
        "offering_id": offering.id,
        "course_code": offering.course.code,
        "course_title": offering.course.title,
        "section": offering.section,
        "term": offering.term.name,
        "meetings": [
            {
                "id": column["meeting_id"],
                "date": column["date"],
                "topic": column["topic"],
            }
            for column in columns
        ],
        "students": rows,
        "stats": _overview_stats(rows, len(columns)),
    }


def _session_matrix(document: dict) -> list[dict]:
    """Flatten rows into session-detail records (CSV/audit use)."""
    detail = []
    for row in document["students"]:
        for session in row["sessions"]:
            detail.append({**row, **session})
    return detail


_STUDENT_HEADERS = [
    "Course",
    "Title",
    "Section",
    "Term",
    "Student",
    "Email",
    "Staff ID",
    "Enrollment",
    "Scheduled meetings",
    "Scheduled hours",
    "Present",
    "Late",
    "Absent",
    "Excused",
    "Attendance %",
    "Hours attended",
    "Grade",
]

_SESSION_HEADERS = [
    "Course",
    "Date",
    "Topic",
    "Status",
    "Reason",
    "Hours credited",
    "Student",
]


def attendance_csv(document: dict, *, detail: bool = False) -> str:
    """Serialize the report as CSV (no BOM; LF line endings).

    Default is the per-student summary — the sheet a registrar
    reads. ``detail=True`` emits the flattened session matrix
    instead, which is what §5.1's "absence reasons" column lives
    in (one row per student × session).
    """
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")

    if detail:
        writer.writerow(_SESSION_HEADERS)
        for row in _session_matrix(document):
            writer.writerow(
                [
                    row["course_code"],
                    row["date"],
                    row["topic"],
                    row["status"],
                    row["reason"],
                    row["hours"],
                    row["student_name"],
                ]
            )
        return buffer.getvalue()

    writer.writerow(_STUDENT_HEADERS)
    for row in document["students"]:
        ratio = row["attendance_ratio"]
        writer.writerow(
            [
                row["course_code"],
                row["course_title"],
                row["section"],
                row["term"],
                row["student_name"],
                row["email"],
                row["staff_id"] or "",
                row["enrollment_status"],
                row["scheduled_meetings"],
                row["scheduled_hours"],
                row["present"],
                row["late"],
                row["absent"],
                row["excused"],
                f"{round(ratio * 100, 1)}%" if row["total_meetings"] else "",
                row["attended_hours"],
                row.get("attendance_grade", {}).get("display", "") or "",
            ]
        )
    return buffer.getvalue()
