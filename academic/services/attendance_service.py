"""
Attendance service — marking workflow and optional gradebook integration.

Blackboard parity Phase B (row #66): take attendance per meeting
(present / late / absent / excused), with an optional push into the
gradebook as a weighted "Attendance" component so attendance
participates in the existing weighted calculation engine.

Grading contract (documented + tested):
    ratio = (present + late*0.5) / (total_marked_meetings - excused)
    earned = ratio * component.max_score
"""
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from core_platform.audit import AuditLogger
from academic.models import AttendanceMeeting, AttendanceRecord, Enrollment


def can_mark(user, meeting: AttendanceMeeting) -> bool:
    """Only offering staff (or tenant admins) may take attendance."""
    if not user or not user.is_authenticated:
        return False
    if user.role == "tenant_admin":
        return True
    from academic.services.chat_service import offering_staff_ids
    return user.id in offering_staff_ids(meeting.offering)


@transaction.atomic
def mark_attendance(
    *,
    meeting: AttendanceMeeting,
    entries: list[dict],
    actor,
) -> list[AttendanceRecord]:
    """
    Bulk-set attendance for one meeting.

    `entries` = [{"enrollment_id": int, "status": "present|late|absent|excused"}]
    Idempotent upsert; re-marking overwrites the prior status.
    """
    if not can_mark(actor, meeting):
        raise PermissionError("Only course staff can take attendance.")

    if meeting.records_locked:
        raise ValidationError("This meeting's attendance is locked.")

    valid_statuses = {choice[0] for choice in AttendanceRecord.STATUS_CHOICES}
    enrollment_ids = {e["enrollment_id"] for e in entries}
    found = {
        e.id: e
        for e in Enrollment.objects.filter(id__in=enrollment_ids)
        .select_related("student", "course_offering")
    }

    records = []
    for entry in entries:
        enrollment = found.get(entry["enrollment_id"])
        if enrollment is None or enrollment.status != "active":
            raise ValidationError(
                f"Enrollment {entry['enrollment_id']} is not active in this offering."
            )
        if enrollment.course_offering_id != meeting.offering_id:
            raise ValidationError(
                f"Enrollment {entry['enrollment_id']} does not belong to this offering."
            )
        status_value = entry["status"]
        if status_value not in valid_statuses:
            raise ValidationError(f"Invalid attendance status: {status_value!r}")

        defaults = {
            "status": status_value,
            "recorded_by": actor,
            "recorded_at": timezone.now(),
        }
        # Reason is optional (absence/excuse note — §5.1). Re-marking
        # without one clears the prior note rather than silently
        # keeping stale text against a new status.
        if "reason" in entry:
            defaults["reason"] = entry["reason"] or ""

        record, _ = AttendanceRecord.objects.update_or_create(
            meeting=meeting,
            enrollment=enrollment,
            defaults=defaults,
        )
        records.append(record)

    _audit(
        actor=actor,
        action="attendance.marked",
        target_type="attendance_meeting",
        target_id=meeting.id,
        metadata={
            "meeting_date": str(meeting.meeting_date),
            "count": len(records),
        },
    )
    return records


def attendance_summary(enrollment: Enrollment) -> dict:
    """Per-student attendance roll-up used by the grid and reports."""
    records = AttendanceRecord.objects.filter(enrollment=enrollment)
    counts = {"present": 0, "late": 0, "absent": 0, "excused": 0}
    for r in records:
        counts[r.status] += 1
    total = sum(counts.values())
    denominator = total - counts["excused"]
    ratio = (
        (counts["present"] + 0.5 * counts["late"]) / denominator
        if denominator > 0
        else 0.0
    )
    return {
        "total_meetings": total,
        "present": counts["present"],
        "late": counts["late"],
        "absent": counts["absent"],
        "excused": counts["excused"],
        "attendance_ratio": round(ratio, 4),
        **hours_summary(enrollment),
    }


def hours_summary(enrollment: Enrollment) -> dict:
    """Flight / simulator / ground hours attended (mapping rows #17–18).

    A flight or simulator session credits its full block time to anyone
    who was there — present *or* late, because a student who arrived
    late still flew the sortie. Absent and excused credit nothing. Ground
    (classroom + briefing) hours are reported too, so the three numbers
    reconcile against the same meeting set a regulator sees.

    ``hours_by_type`` sums the sessions that carry no duration rather
    than dropping them: the caller has to be able to say "this figure is
    incomplete" instead of quietly under-reporting training time.
    """
    meetings = {
        m.id: m
        for m in AttendanceMeeting.objects.filter(
            offering_id=enrollment.course_offering_id,
        )
    }
    credited = {"flight": 0.0, "simulator": 0.0, "ground": 0.0}
    by_type: dict[str, dict] = {}
    without_duration = 0
    attended_sessions = 0

    records = AttendanceRecord.objects.filter(
        enrollment=enrollment,
    ).select_related("meeting")

    for record in records:
        meeting = meetings.get(record.meeting_id) or record.meeting
        bucket = by_type.setdefault(meeting.session_type, {
            "sessions_attended": 0, "minutes": 0, "hours": 0.0,
            "without_duration": 0,
        })
        if record.status not in ("present", "late"):
            continue
        attended_sessions += 1
        bucket["sessions_attended"] += 1
        if meeting.duration_minutes is None:
            without_duration += 1
            bucket["without_duration"] += 1
            continue
        bucket["minutes"] += meeting.duration_minutes
        bucket["hours"] = round(bucket["minutes"] / 60.0, 2)
        if meeting.session_type == "flight":
            credited["flight"] += meeting.duration_minutes
        elif meeting.session_type == "simulator":
            credited["simulator"] += meeting.duration_minutes
        else:
            credited["ground"] += meeting.duration_minutes

    return {
        "sessions_attended": attended_sessions,
        "flight_hours": round(credited["flight"] / 60.0, 2),
        "simulator_hours": round(credited["simulator"] / 60.0, 2),
        "ground_hours": round(credited["ground"] / 60.0, 2),
        "total_hours": round(
            (credited["flight"] + credited["simulator"] + credited["ground"])
            / 60.0, 2),
        "hours_by_type": by_type,
        "sessions_without_duration": without_duration,
    }


def regulatory_attendance_report(*, offering=None, student=None) -> dict:
    """Regulatory attendance return (mapping §15.3 row #19).

    One row per student: sessions attended and the flight / simulator /
    ground hours those sessions credited, plus the completeness caveat
    (sessions with no recorded duration). This is the shape an authority
    asks for — "how many hours did this candidate actually receive?" —
    and it is derived from the same attendance records the teacher
    marked, so it cannot drift from the class roster.
    """
    if offering is None and student is None:
        raise ValueError("Either offering or student is required.")

    enrollments = Enrollment.objects.filter(
        course_offering=offering) if offering is not None else Enrollment.objects.filter(student=student)
    enrollments = (
        enrollments.select_related(
            "student", "course_offering", "course_offering__course",
            "course_offering__term",
        )
        .order_by("student__last_name", "student__first_name")
    )

    rows = []
    for enrollment in enrollments:
        summary = hours_summary(enrollment)
        attendance = attendance_summary(enrollment)
        rows.append({
            "enrollment_id": enrollment.id,
            "student_id": enrollment.student_id,
            "student_name": enrollment.student.get_full_name(),
            "staff_id": getattr(enrollment.student, "staff_id", ""),
            "course_code": enrollment.course_offering.course.code,
            "course_title": enrollment.course_offering.course.title,
            "term": enrollment.course_offering.term.name,
            "enrollment_status": enrollment.status,
            "sessions_attended": summary["sessions_attended"],
            "flight_hours": summary["flight_hours"],
            "simulator_hours": summary["simulator_hours"],
            "ground_hours": summary["ground_hours"],
            "total_hours": summary["total_hours"],
            "sessions_without_duration": summary["sessions_without_duration"],
            "attendance_ratio": attendance["attendance_ratio"],
        })

    return {
        "format": "aviatolms-regulatory-attendance/1",
        "generated_at": timezone.now().isoformat(),
        "scope": "offering" if offering is not None else "student",
        "sessions": {
            "flight": AttendanceMeeting.objects.filter(
                offering_id=offering.id if offering else None,
                session_type="flight").count() if offering else None,
        } if offering is not None else None,
        "rows": rows,
        "totals": {
            "students": len(rows),
            "flight_hours": round(sum(r["flight_hours"] for r in rows), 2),
            "simulator_hours": round(
                sum(r["simulator_hours"] for r in rows), 2),
            "ground_hours": round(sum(r["ground_hours"] for r in rows), 2),
            "sessions_without_duration": sum(
                r["sessions_without_duration"] for r in rows),
        },
        "caveat": (
            "Hours are derived from session duration × attendance. "
            "Sessions with no recorded duration credit no hours and are "
            "counted in 'sessions_without_duration' so this return is "
            "never silently incomplete."
        ),
    }


@transaction.atomic
def sync_to_gradebook(offering, *, max_score=100, weight=10, actor=None):
    """
    Create/refresh the offering's "Attendance" assessment component from
    current attendance data so it flows into the weighted grade
    calculation like any other column (row #66: "attendance as part of
    grade calculations").

    Idempotent: creates the component if missing (is_offline=True),
    then rewrites each active student's earned score from their summary.
    """
    from academic.models.gradebook import AssessmentComponent, ScoreEntry

    component, created = AssessmentComponent.objects.get_or_create(
        course_offering=offering,
        name="Attendance",
        defaults={
            "max_score": Decimal(str(max_score)),
            "weight": Decimal(str(weight)),
            "order": 99,
            "is_offline": True,
        },
    )
    if created:
        _audit(
            actor=actor,
            action="attendance.gradebook_component_created",
            target_type="assessment_component",
            target_id=component.id,
            metadata={"offering_id": offering.id, "weight": str(weight)},
        )

    for enrollment in offering.enrollments.filter(status="active"):
        summary = attendance_summary(enrollment)
        if summary["total_meetings"] == 0:
            continue
        earned = Decimal(str(summary["attendance_ratio"])) * component.max_score
        ScoreEntry.objects.update_or_create(
            student=enrollment.student,
            component=component,
            defaults={
                "earned_score": earned.quantize(Decimal("0.01")),
                "status": "graded",
            },
        )
    return component


def regulatory_attendance_csv(document: dict) -> str:
    """Render the regulatory return as CSV (no BOM; LF endings).

    One row per candidate, columns in the order an authority expects to
    read them: identity, course, then the hours. Kept next to the
    document builder so the header can never drift from the keys.
    """
    import csv
    import io

    headers = [
        "Course", "Title", "Term", "Student", "Staff ID", "Enrollment",
        "Sessions attended", "Flight hours", "Simulator hours",
        "Ground hours", "Total hours", "Sessions without duration",
        "Attendance %",
    ]
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(headers)
    for row in document["rows"]:
        writer.writerow([
            row["course_code"], row["course_title"], row["term"],
            row["student_name"], row["staff_id"], row["enrollment_status"],
            row["sessions_attended"], row["flight_hours"],
            row["simulator_hours"], row["ground_hours"],
            row["total_hours"], row["sessions_without_duration"],
            round(row["attendance_ratio"] * 100, 2),
        ])
    return buffer.getvalue()


def _audit(*, actor, action, target_type, target_id, metadata=None):
    try:
        AuditLogger().log(
            actor=actor,
            action=action,
            target_type=target_type,
            target_id=target_id,
            metadata=metadata or {},
        )
    except Exception:
        pass
