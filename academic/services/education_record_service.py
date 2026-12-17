"""
Student education-record export (FERPA / GDPR §5.1 — docs/lms-upgrade/
Unified_System_Upgrade.md, PART V "Transcript & Attendance Printing/Export").

Assembles the student's own education records into one scoped document:

- transcript          — one row per course offering (latest published grade
                        version), with instructor, credits, completion date
                        and GPA
- grade_records       — the complete grade history (every version, including
                        drafts superseded by corrections — the audit trail)
- assessment_submissions — submitted/timed-out assessment attempts with scores
- attendance          — per-course summary + session-by-session detail
- receipts            — submission receipts (proof of submission)

The document is read from the same tables the student sees in the app,
scoped to a single student, and every generation is audited
(``education_record.exported`` / ``user.record_accessed``).
"""

from __future__ import annotations

import json
import uuid

from django.core.files.base import ContentFile
from django.utils import timezone

from academic.models import (
    AttendanceRecord,
    Enrollment,
    GradeRecord,
)
from academic.services import attendance_service
from assessment.models import AssessmentAttempt, SubmissionReceipt


def _gpa(grade_rows) -> str | None:
    """Letter-grade GPA (same 4.0 scale as the transcript service)."""
    from decimal import Decimal

    letter_to_gp = {
        "A": Decimal("4.00"),
        "A-": Decimal("3.67"),
        "B+": Decimal("3.33"),
        "B": Decimal("3.00"),
        "B-": Decimal("2.67"),
        "C+": Decimal("2.33"),
        "C": Decimal("2.00"),
        "C-": Decimal("1.67"),
        "D+": Decimal("1.33"),
        "D": Decimal("1.00"),
        "F": Decimal("0.00"),
    }
    total = Decimal("0")
    count = 0
    for row in grade_rows:
        gp = letter_to_gp.get(row["letter_grade"] or "")
        if gp is not None:
            total += gp
            count += 1
    if count == 0:
        return None
    return str((total / count).quantize(Decimal("0.01")))


def _instructor_name(offering) -> str | None:
    instructor = offering.instructor
    if instructor is None:
        return None
    return instructor.get_full_name() or instructor.email


def _transcript_rows(student) -> list[dict]:
    """One row per offering — the latest published grade version."""
    latest = {}
    for record in (
        GradeRecord.objects.filter(student=student, state__in=["published", "corrected"])
        .select_related(
            "course_offering",
            "course_offering__course",
            "course_offering__term",
        )
        .order_by("course_offering", "version")
    ):
        # keep the highest version per offering
        latest[record.course_offering_id] = record

    rows = []
    for record in latest.values():
        offering = record.course_offering
        rows.append(
            {
                "course_code": offering.course.code,
                "course_title": offering.course.title,
                "section": offering.section,
                "term": offering.term.name,
                "credits": offering.course.credits,
                "total_score": str(record.total_score),
                "letter_grade": record.letter_grade,
                "grading_scale": record.grading_scale_name,
                "published_at": (record.published_at.isoformat() if record.published_at else None),
                "completion_date": (
                    str(record.published_at.date()) if record.published_at else None
                ),
                "instructor": _instructor_name(offering),
            }
        )
    rows.sort(key=lambda r: (r["term"], r["course_code"]))
    return rows


def _grade_history(student) -> list[dict]:
    """Every grade-record version, in any state (audit trail).

    Unlike the transcript (official record: published/corrected only),
    the history keeps drafts and superseded versions so corrections
    can be traced from the original grade to the published one.
    """
    records = (
        GradeRecord.objects.filter(student=student)
        .select_related(
            "course_offering",
            "course_offering__course",
            "course_offering__term",
        )
        .order_by("course_offering__term__start_date", "course_offering", "version")
    )
    return [
        {
            "course_code": r.course_offering.course.code,
            "course_title": r.course_offering.course.title,
            "term": r.course_offering.term.name,
            "total_score": str(r.total_score),
            "letter_grade": r.letter_grade,
            "state": r.state,
            "version": r.version,
            "correction_reason": r.correction_reason or None,
            "published_at": (r.published_at.isoformat() if r.published_at else None),
        }
        for r in records
    ]


def _assessment_submissions(student) -> list[dict]:
    """Submitted and auto-submitted (timed-out) attempts with scores."""
    attempts = (
        AssessmentAttempt.objects.filter(
            student=student,
            status__in=["submitted", "timed_out"],
        )
        .select_related(
            "assessment",
            "assessment__course_offering",
            "assessment__course_offering__course",
            "assessment__course_offering__term",
        )
        .order_by("-submitted_at")
    )
    rows = []
    for a in attempts:
        receipt = getattr(a, "receipt", None)
        rows.append(
            {
                "assessment_title": a.assessment.title,
                "course_code": a.assessment.course_offering.course.code,
                "course_title": a.assessment.course_offering.course.title,
                "term": a.assessment.course_offering.term.name,
                "attempt_number": a.attempt_number,
                "status": a.status,
                "submitted_at": (a.submitted_at.isoformat() if a.submitted_at else None),
                "total_score": str(a.total_score) if a.total_score is not None else None,
                "percentage": (str(a.percentage) if a.percentage is not None else None),
                "passed": a.passed,
                "time_spent_seconds": a.accumulated_time_seconds,
                "receipt_id": receipt.receipt_id if receipt else None,
            }
        )
    return rows


def _attendance_summary(student) -> dict:
    """Per-course aggregates plus session-by-session detail rows."""
    enrollments = Enrollment.objects.filter(student=student).select_related(
        "course_offering",
        "course_offering__course",
        "course_offering__term",
    )

    summaries = []
    sessions = []
    for enrollment in enrollments:
        offering = enrollment.course_offering
        records = (
            AttendanceRecord.objects.filter(enrollment=enrollment)
            .select_related("meeting")
            .order_by("meeting__meeting_date")
        )
        counts = {"present": 0, "late": 0, "absent": 0, "excused": 0}
        for record in records:
            counts[record.status] = counts.get(record.status, 0) + 1
            sessions.append(
                {
                    "course_code": offering.course.code,
                    "date": str(record.meeting.meeting_date),
                    "topic": record.meeting.topic,
                    "status": record.status,
                    "recorded_at": record.recorded_at.isoformat(),
                }
            )
        total = sum(counts.values())
        attended = counts["present"] + counts["late"] + counts["excused"]
        # §5.3.4: the overall attendance figure is a single converted
        # number, read against the offering's chosen scale (percentage
        # when none applies). The education record carries it both full
        # (attendance_pct, the raw count ratio) and converted
        # (attendance_grade.display), the same surface the attendance
        # report renders.
        summaries.append(
            {
                "course_code": offering.course.code,
                "course_title": offering.course.title,
                "section": offering.section,
                "term": offering.term.name,
                "enrollment_status": enrollment.status,
                "meetings": total,
                **counts,
                "attendance_pct": (round(attended * 100 / total, 1) if total else None),
                "attendance_grade": attendance_service.attendance_grade(
                    attendance_service.scale_for(enrollment.course_offering),
                    round(attended * 100 / total, 2) if total else None,
                ),
            }
        )
    return {"summary": summaries, "sessions": sessions}


def _receipts(student) -> list[dict]:
    """Submission receipts — proof of submission for each attempt."""
    receipts = (
        SubmissionReceipt.objects.filter(attempt__student=student)
        .select_related(
            "attempt",
            "attempt__assessment",
            "attempt__assessment__course_offering",
            "attempt__assessment__course_offering__course",
        )
        .order_by("-submitted_at")
    )
    minutes = lambda seconds: divmod(seconds or 0, 60)  # noqa: E731
    return [
        {
            "receipt_id": r.receipt_id,
            "assessment_title": r.attempt.assessment.title,
            "course_code": r.attempt.assessment.course_offering.course.code,
            "attempt_number": r.attempt.attempt_number,
            "submitted_at": r.submitted_at.isoformat(),
            "sections_completed": r.sections_completed,
            "questions_answered": r.questions_answered,
            "total_questions": r.total_questions,
            "questions_flagged": r.questions_flagged,
            "time_spent": f"{minutes(r.time_spent_total_seconds)[0]}m "
            f"{minutes(r.time_spent_total_seconds)[1]}s",
        }
        for r in receipts
    ]


def build_education_record(student) -> dict:
    """Assemble the student's complete education-record document."""
    transcript = _transcript_rows(student)
    credits = sum(row["credits"] or 0 for row in transcript if row["credits"])
    return {
        "format": "aviatolms-education-record/1",
        "generated_at": timezone.now().isoformat(),
        "student": {
            "id": student.id,
            "email": student.email,
            "first_name": student.first_name,
            "last_name": student.last_name,
            "full_name": student.get_full_name(),
            "role": student.role,
            "staff_id": student.staff_id,
        },
        "transcript": transcript,
        "gpa": _gpa(transcript),
        "credits_earned": credits,
        "grade_records": _grade_history(student),
        "assessment_submissions": _assessment_submissions(student),
        "attendance": _attendance_summary(student),
        "receipts": _receipts(student),
    }


def _export_storage():
    """Private filesystem storage for education-record exports.

    Like DSAR exports, these contain a complete academic record, so
    they never touch the shared media backend — they share the DSAR
    store (BASE_DIR/privacy_exports/, core_platform.export_store) so
    both student-data export types have one listing, one retention
    sweep and one delivery queue. Files are delivered out-of-band by
    staff (FERPA: the record is released to the student or to
    school officials with a legitimate educational interest).
    """
    from core_platform.export_store import student_export_storage

    return student_export_storage()


def export_education_record(student) -> tuple[str, dict]:
    """Write the export document and return (path, summary)."""
    storage = _export_storage()
    document = build_education_record(student)
    path = f"er-{student.id}-{uuid.uuid4().hex[:10]}.json"
    storage.save(path, ContentFile(json.dumps(document, indent=2, default=str).encode("utf-8")))
    summary = {
        "courses": len(document["transcript"]),
        "grade_records": len(document["grade_records"]),
        "assessment_submissions": len(document["assessment_submissions"]),
        "attendance_meetings": len(document["attendance"]["sessions"]),
        "receipts": len(document["receipts"]),
        "gpa": document["gpa"],
        "credits_earned": document["credits_earned"],
        "bytes": storage.size(path),
        "path": path,
    }
    return path, summary
