"""
Instructor availability, absence and classroom assignment
(Phase 3, Sprint 14 — §3.6).

Three things an operations coordinator needs that the Sprint 10 scheduling
engine did not answer:

1. **What an instructor says they can do** — recurring weekly windows they
   declare themselves, which a coordinator may also manage *on their behalf*
   (and that act is audited, because quietly widening someone's availability
   is how a duty breach happens).
2. **Where they are not** — leave, sickness, training and personal absence
   as dated ranges, which override any declaration.
3. **That they are free** — live status, *derived* rather than stored: a
   stored status is a lie the moment the timetable moves.

The classroom link closes the loop with Sprint 13: an instructor assigned to
a room session is as busy as one flying an aircraft, and Sprint 14's whole
point is that assigning them to both at once is refused.
"""

from __future__ import annotations

import datetime

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone


class InstructorAvailabilityWindow(models.Model):
    """
    A recurring weekly window an instructor is available to teach.

    Recurring rather than dated because that is how a teaching roster
    actually works: "Tuesdays and Thursdays, 09:00–16:00" rather than 200
    rows. ``effective_from``/``effective_to`` bound a term, so last year's
    declaration does not quietly authorise this year's timetable.

    ``preference`` separates *can* from *would like to*. Both make the
    instructor assignable; only ``preferred`` makes them a first suggestion.
    """

    PREFERENCE_CHOICES = [
        ("preferred", "Preferred"),
        ("available", "Available"),
        ("unavailable", "Not available"),
    ]

    instructor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="availability_windows",
    )
    weekday = models.PositiveSmallIntegerField(
        help_text="0 = Monday … 6 = Sunday (ISO ordering).",
        validators=[MinValueValidator(0), MaxValueValidator(6)],
    )
    start_time = models.TimeField()
    end_time = models.TimeField()
    preference = models.CharField(
        max_length=12,
        choices=PREFERENCE_CHOICES,
        default="available",
    )
    effective_from = models.DateField(default=timezone.localdate)
    effective_to = models.DateField(
        null=True,
        blank=True,
        help_text="Blank = open-ended.",
    )
    note = models.CharField(max_length=200, blank=True)
    is_active = models.BooleanField(default=True)

    declared_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="availability_windows_declared",
    )
    declared_on_behalf = models.BooleanField(
        default=False,
        help_text="True when a coordinator entered this for the instructor "
        "rather than the instructor entering it themselves.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "operations_instructor_availability"
        ordering = ["weekday", "start_time"]
        indexes = [
            models.Index(fields=["instructor", "weekday"], name="ops_avail_instr_weekday"),
        ]

    def __str__(self):
        return (
            f"{self.instructor_id} · "
            f"{_weekday_name(self.weekday)} {self.start_time:%H:%M}–"
            f"{self.end_time:%H:%M} ({self.preference})"
        )

    @property
    def minutes(self) -> int:
        anchor = datetime.date.today()
        start = datetime.datetime.combine(anchor, self.start_time)
        end = datetime.datetime.combine(anchor, self.end_time)
        return max(0, int((end - start).total_seconds() // 60))

    def covers(self, moment: datetime.datetime) -> bool:
        """
        Does this window contain ``moment``?

        Half-open, matching every other interval in the project: a window
        ending at 16:00 does not make 16:00 busy.
        """
        if not self.is_active:
            return False
        local = timezone.localtime(moment)
        if local.weekday() != self.weekday:
            return False
        day = local.date()
        if self.effective_from and day < self.effective_from:
            return False
        if self.effective_to and day > self.effective_to:
            return False
        return self.start_time <= local.time().replace(tzinfo=None) < self.end_time

    def overlaps_window(self, start: datetime.datetime, end: datetime.datetime) -> bool:
        """Does the window intersect the [start, end) range at all?"""
        return any(self.covers(moment) for moment in _hour_samples(start, end))

    def clean(self):
        if self.end_time <= self.start_time:
            raise ValidationError("An availability window must end after it starts.")
        if self.weekday > 6:
            raise ValidationError("Weekday must be 0 (Monday) to 6 (Sunday).")
        if self.effective_to and self.effective_from and self.effective_to < self.effective_from:
            raise ValidationError("The window cannot end before it begins.")


def _weekday_name(weekday: int) -> str:
    return [
        "Monday",
        "Tuesday",
        "Wednesday",
        "Thursday",
        "Friday",
        "Saturday",
        "Sunday",
    ][max(0, min(6, weekday))]


def _hour_samples(start: datetime.datetime, end: datetime.datetime) -> list[datetime.datetime]:
    """Half-hourly samples across a range — enough to spot any overlap."""
    samples = []
    cursor = start
    step = datetime.timedelta(minutes=30)
    while cursor < end and len(samples) < 96:
        samples.append(cursor)
        cursor += step
    return samples or [start]


class InstructorAbsence(models.Model):
    """
    A dated absence: leave, sickness, training, or personal.

    Absence beats a declared availability window, because an instructor who
    declared "Thursdays 09:00–16:00" and then books annual leave for one
    Thursday is obviously unavailable that Thursday. Recording it as data —
    rather than deleting the declaration — keeps the standing declaration
    intact for the rest of the term.
    """

    CATEGORY_CHOICES = [
        ("leave", "Annual leave"),
        ("sick", "Sick leave"),
        ("training", "Training / professional development"),
        ("personal", "Personal absence"),
        ("duty_rest", "Mandatory duty rest"),
    ]
    STATUS_CHOICES = [
        ("pending", "Pending approval"),
        ("approved", "Approved"),
        ("declined", "Declined"),
    ]

    instructor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="absences",
    )
    start_at = models.DateTimeField()
    end_at = models.DateTimeField()
    category = models.CharField(
        max_length=12,
        choices=CATEGORY_CHOICES,
        default="leave",
    )
    reason = models.CharField(max_length=200, blank=True)
    status = models.CharField(
        max_length=10,
        choices=STATUS_CHOICES,
        default="approved",
    )
    substitute = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="absences_covered",
        help_text="Who is covering, when a coordinator has arranged cover.",
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="absences_approved",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="absences_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "operations_instructor_absence"
        ordering = ["-start_at"]
        indexes = [
            models.Index(fields=["instructor", "start_at"], name="ops_absence_instr_start"),
            models.Index(fields=["status"], name="ops_absence_status"),
        ]

    def __str__(self):
        return f"{self.instructor_id} {self.get_category_display()} {self.start_at:%Y-%m-%d %H:%M}"

    def holds(self, moment: datetime.datetime) -> bool:
        """Only an *approved* absence blocks. A pending request is a request."""
        if self.status != "approved":
            return False
        return self.start_at <= moment < self.end_at

    def overlaps_range(self, start: datetime.datetime, end: datetime.datetime) -> bool:
        return self.start_at < end and start < self.end_at

    def clean(self):
        if self.end_at <= self.start_at:
            raise ValidationError("An absence must end after it starts.")
        hours = (self.end_at - self.start_at).total_seconds() / 3600
        if hours > 24 * 60:
            raise ValidationError(
                "An absence longer than 60 days belongs in the HR system, "
                "not as a scheduling block."
            )


class ClassroomInstructorAssignment(models.Model):
    """
    An instructor attached to a room booking.

    A separate model rather than only ``ClassroomBooking.instructor`` because
    Sprint 13 allowed *one* teacher field — who is nominally responsible for
    the session — while an operations coordinator may staff it with several
    people: a co-lead, an assistant, an examiner observing.

    So the two are complementary, not duplicates: ``ClassroomBooking.instructor``
    is the nominal teacher, and these rows are everyone attached to the
    session. ``room_commitments`` reads both, because an instructor who is
    only an assistant is exactly as busy as one who is nominal.
    """

    ROLE_CHOICES = [
        ("lead", "Lead instructor"),
        ("assistant", "Assistant"),
        ("observer", "Observer"),
    ]

    booking = models.ForeignKey(
        "operations.ClassroomBooking",
        on_delete=models.CASCADE,
        related_name="assignments",
    )
    instructor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="classroom_assignments",
    )
    role = models.CharField(max_length=10, choices=ROLE_CHOICES, default="lead")
    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="classroom_assignments_made",
    )
    assigned_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "operations_classroom_instructor_assignment"
        ordering = ["booking_id", "role"]
        constraints = [
            models.UniqueConstraint(
                fields=["booking", "instructor"],
                name="uniq_instructor_per_classroom_booking",
            ),
        ]

    def __str__(self):
        return f"{self.instructor_id} {self.role} · booking {self.booking_id}"

    @property
    def start_at(self) -> datetime.datetime:
        return self.booking.start_at

    @property
    def end_at(self) -> datetime.datetime:
        return self.booking.end_at

    def clean(self):
        if self.instructor_id and self.booking_id:
            if self.booking.instructor_id == self.instructor_id:
                raise ValidationError(
                    f"{self.instructor_id} is already the nominal instructor on this booking."
                )
        # Two assignment-rows marked lead is a data-entry error; the nominal
        # teacher above is not counted, because a co-lead alongside them is a
        # legitimate arrangement. Assistants are always fine.
        if self.role == "lead" and not self.pk:
            others = ClassroomInstructorAssignment.objects.filter(
                booking_id=self.booking_id,
                role="lead",
            ).exclude(pk=self.pk or 0)
            if others.exists():
                raise ValidationError("This session already has a co-lead assigned.")
