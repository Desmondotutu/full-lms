"""
Scheduling & resource management models (Phase 2, Sprint 10 — blueprint
Part III §3.2 scheduling; feeds I8).

Two rows power the sprint's acceptance criterion — *double-booking an
aircraft or exceeding duty time is blocked with a clear explanation and
alternatives*:

1. **ResourceBooking** — one conflict-checked time window over an aircraft
   (type, optionally a specific tail), an instructor and a student. All
   enforcement (conflicts, type-certificate gate, stage prerequisites,
   duty-time policy) lives in ``aviation.services.scheduling``; the model
   carries only the invariants that must hold wherever a row is written.

2. **DutyTimePolicy** — the configurable regulatory limits (FAA/EASA-style)
   the scheduler warns or hard-blocks against. Operators choose their
   posture: ``hard_block=False`` warns before breach, ``hard_block=True``
   refuses the booking.

Imports into ``aviation.models`` so Django's model registry and migrations
see them as part of the aviation app.
"""

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from decimal import Decimal


class ResourceBooking(models.Model):
    """A bookable slot on a person or resource (Sprint 10 task 1).

    One row books up to three things at once — an aircraft, an instructor
    and a student — into a single time window. ``tail_number`` refines the
    aircraft claim: when set, the booking holds that specific airframe
    (and any type-level, tail-less booking of the same type); when empty,
    the booking claims the whole *type*, which is what a training-op
    "we'll fly a C172" reservation means.
    """

    BOOKING_TYPE_CHOICES = [
        ("flight", "Flight"),
        ("simulator", "Simulator session"),
        ("ground", "Ground lesson / briefing"),
    ]
    STATUS_CHOICES = [
        ("scheduled", "Scheduled"),
        ("completed", "Completed"),
        ("cancelled", "Cancelled"),
    ]

    institution = models.ForeignKey(
        "academic.Institution", on_delete=models.CASCADE,
        related_name="resource_bookings",
    )
    booking_type = models.CharField(max_length=10, choices=BOOKING_TYPE_CHOICES,
                                    default="flight")
    aircraft_type = models.ForeignKey(
        "aviation.AircraftType", on_delete=models.PROTECT, null=True,
        blank=True, related_name="bookings",
    )
    tail_number = models.CharField(
        max_length=20, blank=True,
        help_text="Specific airframe registration; conflicts key on it when "
                  "set, otherwise on the whole aircraft type.",
    )
    student = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
        blank=True, related_name="bookings_as_student",
    )
    instructor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
        blank=True, related_name="bookings_as_instructed",
    )
    stage = models.ForeignKey(
        "aviation.TrainingStage", on_delete=models.SET_NULL, null=True,
        blank=True, related_name="bookings",
    )
    start_at = models.DateTimeField()
    end_at = models.DateTimeField()
    purpose = models.CharField(
        max_length=150, blank=True,
        help_text="What the slot is for, e.g. 'PPL stage 2 — navigation'.",
    )
    status = models.CharField(max_length=12, choices=STATUS_CHOICES,
                              default="scheduled")
    notes = models.TextField(blank=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
        blank=True, related_name="resource_bookings_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "aviation_resource_booking"
        ordering = ["start_at", "id"]
        indexes = [
            models.Index(fields=["status", "start_at"],
                         name="rb_status_start"),
            models.Index(fields=["aircraft_type", "start_at"],
                         name="rb_type_start"),
        ]

    def __str__(self):
        who = self.student or self.instructor or "?"
        return f"{who} · {self.start_at:%Y-%m-%d %H:%M} · {self.get_booking_type_display()}"

    @property
    def duration_minutes(self) -> int:
        if not self.start_at or not self.end_at:
            return 0
        return max(0, int((self.end_at - self.start_at).total_seconds() // 60))

    @property
    def claims_duty(self) -> bool:
        """Flight and simulator time count against duty limits; a ground
        lesson does not — you cannot breach flight-duty limits briefing."""
        return self.booking_type in ("flight", "simulator")

    def overlaps(self, start, end) -> bool:
        """Half-open interval overlap: touching endpoints do not conflict."""
        return self.start_at < end and start < self.end_at

    def clean(self):
        if self.start_at and self.end_at and self.end_at <= self.start_at:
            raise ValidationError("A booking must end after it starts.")
        needs_aircraft = self.booking_type in ("flight", "simulator")
        if needs_aircraft and not self.aircraft_type_id:
            raise ValidationError(
                "A flight or simulator booking needs an aircraft type."
            )
        if self.booking_type == "ground" and self.aircraft_type_id:
            raise ValidationError(
                "A ground booking holds no aircraft — leave aircraft_type "
                "empty or book a flight/simulator instead."
            )
        if not self.student_id and not self.instructor_id:
            raise ValidationError(
                "A booking needs at least a student or an instructor — a "
                "slot nobody attends is not a schedule."
            )
        if (
            self.booking_type == "flight"
            and self.aircraft_type_id
            and getattr(self.aircraft_type, "simulator_only", False)
        ):
            raise ValidationError(
                f"{self.aircraft_type.code} is a simulator-only type; it "
                "cannot be booked as a flight."
            )


class DutyTimePolicy(models.Model):
    """Configurable regulatory duty limits (Sprint 10 task 2).

    Warnings fire at ``warn_at_percent`` of every limit; breaches are hard
    blocks when ``hard_block`` is on and advisory warnings when it is off —
    "warnings before breach, hard blocks per policy configuration".
    """

    institution = models.ForeignKey(
        "academic.Institution", on_delete=models.CASCADE,
        related_name="duty_policies",
    )
    name = models.CharField(max_length=100)
    authority = models.CharField(
        max_length=10,
        choices=[
            ("none", "Operator default"),
            ("faa", "FAA"),
            ("easa", "EASA"),
            ("icao", "ICAO"),
        ],
        default="easa",
    )
    max_flight_hours_day = models.DecimalField(
        max_digits=4, decimal_places=2, default=Decimal("8.00"),
        help_text="Max flight hours a person may be scheduled+flown per day.",
    )
    max_flight_hours_week = models.DecimalField(
        max_digits=4, decimal_places=2, default=Decimal("35.00"),
        help_text="Max flight hours per calendar week (Mon–Sun).",
    )
    max_consecutive_days = models.PositiveSmallIntegerField(
        default=6,
        help_text="Max consecutive days with flight activity before rest.",
    )
    warn_at_percent = models.PositiveSmallIntegerField(
        default=80,
        help_text="Warn once this percentage of a limit is projected.",
    )
    hard_block = models.BooleanField(
        default=True,
        help_text="On: a booking past a limit is refused. Off: it is "
                  "allowed with a warning attached.",
    )
    is_active = models.BooleanField(default=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
        blank=True, related_name="duty_policies_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "aviation_duty_time_policy"
        ordering = ["institution_id", "name"]

    def __str__(self):
        return f"{self.name} ({self.get_authority_display()})"

    def clean(self):
        if self.max_flight_hours_day is not None and self.max_flight_hours_day <= 0:
            raise ValidationError(
                "Daily flight-hour limit must be greater than zero."
            )
        if (
            self.max_flight_hours_week is not None
            and self.max_flight_hours_day is not None
            and self.max_flight_hours_week < self.max_flight_hours_day
        ):
            raise ValidationError(
                "The weekly limit cannot be lower than the daily limit — "
                "nobody could ever satisfy both."
            )
        if self.max_consecutive_days is not None and self.max_consecutive_days < 1:
            raise ValidationError(
                "Consecutive-day limit must be at least 1."
            )
        if not (1 <= self.warn_at_percent <= 100):
            raise ValidationError("warn_at_percent must be between 1 and 100.")
        if self.is_active:
            # Exactly ONE active policy governs the tenant at a time.
            # Two conflicting limit sets would make every refusal
            # unauditable ("which policy said no?") — the scheduler
            # resolves the active policy tenant-wide, so the invariant is
            # tenant-wide too (``institution`` records whose operator the
            # policy belongs to).
            siblings = DutyTimePolicy.objects.filter(is_active=True)
            if self.pk:
                siblings = siblings.exclude(pk=self.pk)
            if siblings.exists():
                raise ValidationError(
                    "Another active duty policy already exists — deactivate "
                    "it first so exactly one policy governs scheduling."
                )
