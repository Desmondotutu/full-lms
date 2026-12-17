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

from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone


class AttendanceMeeting(models.Model):
    """A single class meeting for which attendance is taken."""

    # Sprint 27 (Mapping §15.3 rows #17–18): a training session is
    # attended the same way a classroom meeting is — the difference is
    # what it logs. A flight or simulator session credits *hours* that a
    # regulator counts, so the session type is what lets the attendance
    # roll-up report ground, flight and simulator time separately.
    SESSION_TYPE_CHOICES = [
        ("classroom", "Classroom / ground school"),
        ("flight", "Flight training session"),
        ("simulator", "Simulator session"),
        ("briefing", "Briefing / debrief"),
    ]

    offering = models.ForeignKey(
        "academic.CourseOffering",
        on_delete=models.CASCADE,
        related_name="attendance_meetings",
    )
    session_type = models.CharField(
        max_length=12,
        choices=SESSION_TYPE_CHOICES,
        default="classroom",
        help_text="What kind of training this session is; drives how its "
        "hours are counted in regulatory reporting.",
    )
    # Optional links that make a flight/simulator session auditable: a
    # regulator asking "which aircraft type was this hour flown in?"
    # should get an answer, not an aggregate.
    aircraft_type = models.ForeignKey(
        "aviation.AircraftType",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="attendance_meetings",
        help_text="Aircraft type flown/simulated in this session (optional).",
    )
    instructor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="attendance_meetings_instructed",
        help_text="Instructor who delivered the session (optional).",
    )
    meeting_date = models.DateField()
    topic = models.CharField(
        max_length=255,
        blank=True,
        help_text="Optional agenda/topic for the meeting.",
    )
    duration_minutes = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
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
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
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

    @property
    def credited_hours(self) -> float | None:
        """Hours this session credits to anyone who attended it.

        ``None`` when no duration was recorded: an un-set duration must
        never silently become "0.0 hours flown" in a regulatory return.
        """
        if self.duration_minutes is None:
            return None
        return round(self.duration_minutes / 60.0, 2)

    @property
    def is_training_session(self) -> bool:
        return self.session_type in ("flight", "simulator")


class AttendanceRecord(models.Model):
    """One student's attendance status for one meeting."""

    STATUS_CHOICES = [
        ("present", "Present"),
        ("late", "Late"),
        ("absent", "Absent"),
        ("excused", "Excused"),
    ]

    meeting = models.ForeignKey(
        AttendanceMeeting,
        on_delete=models.CASCADE,
        related_name="records",
    )
    enrollment = models.ForeignKey(
        "academic.Enrollment",
        on_delete=models.CASCADE,
        related_name="attendance_records",
        help_text="The active enrollment of the student in the meeting's offering.",
    )
    status = models.CharField(max_length=10, choices=STATUS_CHOICES)
    reason = models.CharField(
        max_length=255,
        blank=True,
        help_text=(
            "Absence/excuse reason shown in the attendance report "
            "(Unified_System_Upgrade §5.1 'absence reasons'). Recorded "
            "for any status; most useful for absent/excused."
        ),
    )
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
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
            raise ValidationError("Enrollment must belong to the same offering as the meeting.")


class AttendancePolicy(models.Model):
    """Per-offering attendance settings (INSTRUCTOR-COURSE-VIEW-SPEC §5.3).

    How a status counts towards a student's overall attendance figure, and
    whether that figure becomes a gradebook column:

      * ``present_value`` / ``late_value`` / ``absent_value`` — the percentage
        each status is worth (defaults 100 / 50 / 0).
      * ``excused_value`` — blank means "no value"; it can only be counted once
        a number is supplied, which is why ``include_excused`` requires it.
      * ``include_excused`` — off by default: an excused session is dropped
        from the denominator rather than scored.
      * ``use_as_grade`` — on by default: attendance is pushed into the
        gradebook as a weighted component.
      * ``grading_scale`` — the scale the overall attendance figure is read
        against; ``None`` falls back to the course's own scale.

    One row per offering. The defaults reproduce the grading contract that
    predates this model, so a course that never opens the panel keeps the
    exact figure it had before: (present + late × 0.5) / (marked − excused).
    """

    DEFAULT_PRESENT = Decimal("100")
    DEFAULT_LATE = Decimal("50")
    DEFAULT_ABSENT = Decimal("0")
    DEFAULT_WEIGHT = Decimal("10")
    MIN_VALUE = Decimal("0")
    MAX_VALUE = Decimal("100")

    offering = models.OneToOneField(
        "academic.CourseOffering",
        on_delete=models.CASCADE,
        related_name="attendance_policy",
    )
    present_value = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=DEFAULT_PRESENT,
        help_text="Percentage credited for a 'present' mark.",
    )
    late_value = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=DEFAULT_LATE,
        help_text="Percentage credited for a 'late' mark.",
    )
    absent_value = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=DEFAULT_ABSENT,
        help_text="Percentage credited for an 'absent' mark.",
    )
    excused_value = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
        help_text=(
            "Percentage credited for an 'excused' mark. Blank means no value "
            "is defined; required once excused sessions are counted."
        ),
    )
    include_excused = models.BooleanField(
        default=False,
        help_text=(
            "Off: excused sessions are excluded from the calculation. On: "
            "they count in the denominator using 'excused value'."
        ),
    )
    use_as_grade = models.BooleanField(
        default=True,
        help_text="Push the attendance figure into the gradebook as a column.",
    )
    gradebook_weight = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=DEFAULT_WEIGHT,
        help_text="Weight of the attendance gradebook column, as a percentage.",
    )
    grading_scale = models.ForeignKey(
        "academic.GradingScale",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="attendance_policies",
        help_text="Scale for the overall attendance figure (course default when unset).",
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="attendance_policies_updated",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name_plural = "attendance policies"

    def __str__(self):
        return f"Attendance policy — {self.offering}"

    # ── Values the calculation actually reads ───────────────────────────

    @property
    def value_by_status(self) -> dict[str, Decimal]:
        """Per-status credit as a ratio (100% → Decimal('1')).

        An unset excused value reads as zero credit; the ``include_excused``
        guard in :meth:`clean` is what stops that from being reachable by
        accident.
        """
        return {
            "present": self.present_value / Decimal("100"),
            "late": self.late_value / Decimal("100"),
            "absent": self.absent_value / Decimal("100"),
            "excused": (self.excused_value or Decimal("0")) / Decimal("100"),
        }

    def clean(self):
        errors: dict[str, str] = {}
        for field in (
            "present_value",
            "late_value",
            "absent_value",
            "excused_value",
            "gradebook_weight",
        ):
            value = getattr(self, field)
            if value is None:
                continue
            if value < self.MIN_VALUE or value > self.MAX_VALUE:
                errors[field] = "Value must be between 0 and 100."
        if self.include_excused and self.excused_value is None:
            errors["excused_value"] = (
                "An excused value is required before excused sessions can "
                "be included in the calculation."
            )
        if errors:
            raise ValidationError(errors)
