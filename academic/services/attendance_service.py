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
