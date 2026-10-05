"""
Attendance models — per-meeting attendance tracking.

Blackboard Learn Ultra parity Phase B (docs/compare/blackboard-gap-analysis.md,
matrix row #66):

- AttendanceMeeting: one class meeting of a CourseOffering (date + topic).
  Meetings are the columns of the attendance grid.
- AttendanceRecord: one student's status for one meeting
  (present / late / absent / excused). Unique per (meeting, enrollment).

Attendance can optionally be pushed into the gradebook as a weighted
"Attendance" component (academic.services.attendance_service.sync_to_gradebook)
so it participates in the existing weighted calculation engine like any
other column.
"""
from django.conf import settings
from django.db import models
from django.utils import timezone


class AttendanceMeeting(models.Model):
    """A single class meeting for which attendance is taken."""

    offering = models.ForeignKey(
        "academic.CourseOffering", on_delete=models.CASCADE,
        related_name="attendance_meetings",
    )
    meeting_date = models.DateField()
    topic = models.CharField(
        max_length=255, blank=True,
        help_text="Optional agenda/topic for the meeting.",
    )
    duration_minutes = models.PositiveSmallIntegerField(
        null=True, blank=True,
        help_text=(
            "Length of this meeting in minutes. Drives the "
            "'hours attended' figure in the per-course attendance "
            "report (Unified_System_Upgrade §5.1). Sessions with no "
            "recorded duration are excluded from the hours total so "
            "an un-set duration never inflates attendance hours."
        ),
    )
    notes = models.TextField(blank=True)
    records_locked = models.BooleanField(
        default=False,
        help_text="Locked meetings are read-only (end-of-term archival).",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="attendance_meetings_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["offering", "-meeting_date"]
        unique_together = [("offering", "meeting_date")]
        indexes = [models.Index(fields=["offering", "meeting_date"])]

    def __str__(self):
        return f"{self.offering} — {self.meeting_date}"

    @property
    def marked_count(self) -> int:
        return self.records.count()


class AttendanceRecord(models.Model):
    """One student's attendance status for one meeting."""

    STATUS_CHOICES = [
        ("present", "Present"),
        ("late", "Late"),
        ("absent", "Absent"),
        ("excused", "Excused"),
    ]

    meeting = models.ForeignKey(
        AttendanceMeeting, on_delete=models.CASCADE, related_name="records",
    )
    enrollment = models.ForeignKey(
        "academic.Enrollment", on_delete=models.CASCADE,
        related_name="attendance_records",
        help_text="The active enrollment of the student in the meeting's offering.",
    )
    status = models.CharField(max_length=10, choices=STATUS_CHOICES)
    reason = models.CharField(
        max_length=255, blank=True,
        help_text=(
            "Absence/excuse reason shown in the attendance report "
            "(Unified_System_Upgrade §5.1 'absence reasons'). Recorded "
            "for any status; most useful for absent/excused."
        ),
    )
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="attendance_records_entered",
    )
    recorded_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["meeting", "enrollment__student__last_name"]
        unique_together = [("meeting", "enrollment")]

    def __str__(self):
        return f"{self.enrollment.student} @ {self.meeting}: {self.status}"

    def clean(self):
        from django.core.exceptions import ValidationError
        if (
            self.enrollment_id
            and self.meeting_id
            and self.enrollment.course_offering_id != self.meeting.offering_id
        ):
            raise ValidationError(
                "Enrollment must belong to the same offering as the meeting."
            )
