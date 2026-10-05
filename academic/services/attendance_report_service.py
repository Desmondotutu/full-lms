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

from django.utils import timezone

from academic.models import (
    AttendanceMeeting, AttendanceRecord, Enrollment,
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
        for m in AttendanceMeeting.objects.filter(offering_id=offering_id)
        .order_by("meeting_date", "id")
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


def _summary_from_marks(marks: dict) -> dict:
    """Grading-contract roll-up computed from already-loaded marks.

    Mirrors ``attendance_service.attendance_summary`` exactly, but
    without re-querying — a roster export loads every student's
    records once, so per-enrollment queries (2 × N) become 1.
    """
    counts = {code: 0 for code in STATUS_ORDER}
    for record in marks.values():
        counts[record.status] = counts.get(record.status, 0) + 1
    total = sum(counts.values())
    denominator = total - counts["excused"]
    ratio = (
        (counts["present"] + 0.5 * counts["late"]) / denominator
        if denominator > 0 else 0.0
    )
    return {
        "total_meetings": total,
        "present": counts["present"],
        "late": counts["late"],
        "absent": counts["absent"],
        "excused": counts["excused"],
        "attendance_ratio": round(ratio, 4),
    }


def _student_rows(enrollments, columns_by_offering: dict,
                  marks_by_enrollment: dict) -> list[dict]:
    """One report row per enrollment, with its session matrix.

    All attendance rows are pre-loaded (``marks_by_enrollment``) and
    every meeting's duration comes from ``columns_by_offering``, so
    building a 30-student roster costs no further queries.
    """
    rows = []
    for enrollment in enrollments:
        offering = enrollment.course_offering
        columns = columns_by_offering[offering.id]
        marks = marks_by_enrollment.get(enrollment.id, {})
        summary = _summary_from_marks(marks)

        attended_hours = 0.0
        for column in columns:
            record = marks.get(column["meeting_id"])
            if record is not None and record.status in ATTENDED_STATUSES:
                attended_hours += column["hours"]

        sessions = [
            {
                "date": column["date"],
                "topic": column["topic"],
                "status": (
                    marks[column["meeting_id"]].status
                    if column["meeting_id"] in marks else "unmarked"
                ),
                "reason": (
                    marks[column["meeting_id"]].reason
                    if column["meeting_id"] in marks else ""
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
        rows.append({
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
        })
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
        block.append({
            "course_code": course_code,
            "course_title": first["course_title"],
            "section": first["section"],
            "term": first["term"],
            "roster_size": len(course_rows),
            "scheduled_meetings": first["scheduled_meetings"],
            "scheduled_hours": first["scheduled_hours"],
            "meetings_without_duration": first["meetings_without_duration"],
            "total_hours_attended": round(
                sum(r["attended_hours"] for r in course_rows), 2),
        })
    return block


def build_attendance_report(
    *, offering=None, student=None, include_waitlisted=False,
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
        enrollments = (
            enrollments
            .select_related(
                "student", "course_offering",
                "course_offering__course", "course_offering__term",
            )
            .order_by("student__last_name", "student__first_name")
        )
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
            Enrollment.objects
            .filter(student=student)
            .select_related(
                "student", "course_offering",
                "course_offering__course", "course_offering__term",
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
    columns_by_offering = {
        oid: _meeting_columns(oid) for oid in offerings
    }
    # One query for the whole document's attendance marks.
    marks_by_enrollment: dict[int, dict] = defaultdict(dict)
    for record in (
        AttendanceRecord.objects
        .filter(enrollment_id__in=[e.id for e in enrollments])
    ):
        marks_by_enrollment[record.enrollment_id][record.meeting_id] = record
    rows = _student_rows(enrollments, columns_by_offering,
                         marks_by_enrollment)

    return {
        "format": DOCUMENT_FORMAT,
        "generated_at": timezone.now().isoformat(),
        "scope": scope,
        "subject_id": subject_id,
        **({"subject_name": subject.get_full_name()} if subject else {}),
        "header": header,
        "report": {
            "students": len(rows),
            "sessions": sum(
                len(c) for c in columns_by_offering.values()),
            "meetings_without_duration": sum(
                _course_hours(c)["meetings_without_duration"]
                for c in columns_by_offering.values()),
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


def _session_matrix(document: dict) -> list[dict]:
    """Flatten rows into session-detail records (CSV/audit use)."""
    detail = []
    for row in document["students"]:
        for session in row["sessions"]:
            detail.append({**row, **session})
    return detail


_STUDENT_HEADERS = [
    "Course", "Title", "Section", "Term", "Student", "Email",
    "Staff ID", "Enrollment", "Scheduled meetings", "Scheduled hours",
    "Present", "Late", "Absent", "Excused", "Attendance %",
    "Hours attended",
]

_SESSION_HEADERS = [
    "Course", "Date", "Topic", "Status", "Reason",
    "Hours credited", "Student",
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
            writer.writerow([
                row["course_code"], row["date"], row["topic"],
                row["status"], row["reason"], row["hours"],
                row["student_name"],
            ])
        return buffer.getvalue()

    writer.writerow(_STUDENT_HEADERS)
    for row in document["students"]:
        ratio = row["attendance_ratio"]
        writer.writerow([
            row["course_code"], row["course_title"], row["section"],
            row["term"], row["student_name"], row["email"],
            row["staff_id"] or "", row["enrollment_status"],
            row["scheduled_meetings"], row["scheduled_hours"],
            row["present"], row["late"], row["absent"], row["excused"],
            f"{round(ratio * 100, 1)}%" if row["total_meetings"] else "",
            row["attended_hours"],
        ])
    return buffer.getvalue()
