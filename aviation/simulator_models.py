"""
Simulator fleet (Phase 3, Sprint 15 — Part III §3.7).

Three models, each answering one question the plan asks for:

* :class:`Simulator` — **the registry**. A simulator is a *specific unit*
  ("FNPT-II #2"), not a type: the registry says which airframe is in room 2,
  what qualification level it holds, where it lives and whether it is in
  service.
* :class:`SimulatorMaintenance` — **maintenance tracking**: inspection,
  calibration, repair and qualification checks, with an optional ``next_due``
  so a completed calibration schedules the next one instead of living in a
  spreadsheet.
* :class:`SimulatorSession` — **the bridge to the training record**. Logging a
  session writes a ``FlightLogEntry`` (Phase 2) and keeps a pointer to it, so
  the regulatory hours appear in the student's record *and* the row that
  produced them is traceable. One session per booking, enforced in the
  database rather than only in the service.

Deliberately **not** a new booking engine. A simulator is booked through the
Sprint 10 ``ResourceBooking`` with ``booking_type="simulator"`` and
``tail_number`` set to the unit's code, which means conflict detection, duty
projection and the type-certificate gate are the ones already enforced and
tested. A second scheduler would be a second answer.
"""
from __future__ import annotations

import datetime
from typing import Optional

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone


class Simulator(models.Model):
    """
    One simulator in the fleet.

    ``aircraft_type`` points at a simulator-only ``AircraftType`` so the
    Sprint 7 certificate gate and the Phase 2 flight log speak the same
    vocabulary: the hours a student logs here are hours on that type.
    """

    QUALIFICATION_LEVELS = [
        ("atd", "Aircraft Training Device (ATD)"),
        ("fnpt", "Flight Navigation Procedural Trainer (FNPT)"),
        ("ffs", "Full Flight Simulator (FFS)"),
    ]
    STATUS_CHOICES = [
        ("available", "In service"),
        ("maintenance", "Out for maintenance"),
        ("retired", "Retired"),
    ]

    institution = models.ForeignKey(
        "academic.Institution", on_delete=models.CASCADE,
        related_name="simulators",
    )
    code = models.CharField(
        max_length=20,
        help_text="Unit designation, e.g. FNPT-02. Also the booking's "
                  "tail number, so it must be unique in the fleet.",
    )
    name = models.CharField(max_length=120)
    aircraft_type = models.ForeignKey(
        "aviation.AircraftType", on_delete=models.PROTECT,
        related_name="simulators",
        help_text="Simulator-only type this unit delivers.",
    )
    manufacturer = models.CharField(max_length=100, blank=True)
    model = models.CharField(max_length=100, blank=True)
    serial_number = models.CharField(max_length=60, blank=True)
    qualification_level = models.CharField(
        max_length=10, choices=QUALIFICATION_LEVELS, default="fnpt",
        help_text="Regulatory class of the device (14 CFR §110 / CS-FSTD).",
    )
    location = models.CharField(max_length=120, blank=True)
    status = models.CharField(
        max_length=12, choices=STATUS_CHOICES, default="available",
    )
    notes = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "aviation_simulator"
        ordering = ["code"]
        constraints = [
            models.UniqueConstraint(
                fields=["institution", "code"], name="uniq_simulator_code_per_inst",
            ),
        ]

    def __str__(self):
        return f"{self.code} · {self.name}"

    @property
    def in_service(self) -> bool:
        return self.is_active and self.status != "retired"

    @property
    def loggable(self) -> bool:
        """Whether sessions on this unit may be written to the record."""
        return self.in_service and self.status == "available"

    def maintenance_window(self, at=None) -> "SimulatorMaintenance | None":
        """The open record that takes this unit out of service right now."""
        moment = at or timezone.now()
        return (
            self.maintenance_records.filter(
                status__in=("scheduled", "in_progress"),
                scheduled_for__lte=moment,
            )
            .order_by("-scheduled_for")
            .first()
        )

    def clean(self):
        if self.aircraft_type_id and not self.aircraft_type.simulator_only:
            raise ValidationError(
                f"{self.aircraft_type.code} is not a simulator-only type. A "
                "simulator delivers a type that cannot fly; point it at a "
                "simulator-only AircraftType instead."
            )
        if self.status == "retired" and self.is_active:
            raise ValidationError(
                "A retired simulator cannot also be active — retire it so it "
                "leaves the booking list and the board."
            )


class SimulatorMaintenance(models.Model):
    """
    One maintenance or qualification event on a simulator.

    ``next_due`` on a completed record is what makes the tracking worth
    having: the calendar shows the *next* calibration without anyone
    remembering the last one, which is exactly the gap the Sprint 11 QMS
    keeps finding in paper.
    """

    KIND_CHOICES = [
        ("inspection", "Inspection"),
        ("calibration", "Calibration"),
        ("qualification_check", "Qualification check"),
        ("repair", "Repair"),
        ("upgrade", "Software / hardware upgrade"),
    ]
    STATUS_CHOICES = [
        ("scheduled", "Scheduled"),
        ("in_progress", "In progress"),
        ("completed", "Completed"),
        ("cancelled", "Cancelled"),
    ]

    simulator = models.ForeignKey(
        "aviation.Simulator", on_delete=models.CASCADE,
        related_name="maintenance_records",
    )
    kind = models.CharField(max_length=20, choices=KIND_CHOICES,
                            default="inspection")
    status = models.CharField(max_length=12, choices=STATUS_CHOICES,
                              default="scheduled")
    scheduled_for = models.DateTimeField(
        help_text="When the unit goes (or came) out of service.",
    )
    completed_at = models.DateTimeField(null=True, blank=True)
    next_due = models.DateTimeField(
        null=True, blank=True,
        help_text="When the next check of this kind falls due.",
    )
    duration_minutes = models.PositiveIntegerField(
        default=0, help_text="Work time on the unit.",
    )
    reference = models.CharField(
        max_length=60, blank=True,
        help_text="Quality certificate or work-order reference.",
    )
    performed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
        blank=True, related_name="simulator_maintenance_performed",
    )
    notes = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "aviation_simulator_maintenance"
        ordering = ["-scheduled_for", "-id"]
        indexes = [
            models.Index(fields=["simulator", "scheduled_for"],
                         name="sim_maint_sim_when"),
            models.Index(fields=["status", "scheduled_for"],
                         name="sim_maint_status_when"),
        ]

    def __str__(self):
        return (f"{self.simulator_id} · {self.get_kind_display()} · "
                f"{self.scheduled_for:%Y-%m-%d %H:%M}")

    @property
    def blocks_booking(self) -> bool:
        """An open event that has started takes the unit out of service."""
        return (
            self.status in ("scheduled", "in_progress")
            and self.scheduled_for <= timezone.now()
        )

    @property
    def until(self) -> Optional[datetime.datetime]:
        """
        When the unit comes back.

        A completed record's own end; an open one has no end, which is
        exactly why it keeps the unit out of service.
        """
        if self.status == "completed":
            return self.completed_at
        if self.status in ("scheduled", "in_progress"):
            return None
        return self.scheduled_for

    def overlaps(self, start, end) -> bool:
        """
        Does this maintenance window clash with a booking window?

        Half-open, like every other booking rule in the system. An *open*
        record that started before the window blocks it — a unit under
        calibration cannot also be flying a session — but it does not block
        a session that ran **before** the calibration started, which is how a
        delivered session stays loggable while the unit is being worked on.
        """
        if self.status not in ("scheduled", "in_progress", "completed"):
            return False
        end_of_record = self.until
        if end_of_record is None:
            return self.scheduled_for < end
        return self.scheduled_for < end and start < end_of_record

    def clean(self):
        if self.completed_at and self.status != "completed":
            raise ValidationError(
                "Only a completed record carries a completion time."
            )
        if self.status == "completed" and not self.completed_at:
            raise ValidationError(
                "A completed maintenance record needs a completion time."
            )
        if self.next_due and self.next_due < self.scheduled_for:
            raise ValidationError(
                "The next check cannot fall due before this one."
            )


class SimulatorSession(models.Model):
    """
    A delivered simulator session, and the training-record row it produced.

    The link is what makes "hours counted per the configured authority"
    auditable: a regulator asking where 6 simulator hours came from gets a
    simulator, a booking and a log entry, not an aggregate.
    """

    booking = models.OneToOneField(
        "aviation.ResourceBooking", on_delete=models.CASCADE,
        related_name="simulator_session",
    )
    simulator = models.ForeignKey(
        "aviation.Simulator", on_delete=models.CASCADE,
        related_name="sessions",
    )
    log_entry = models.OneToOneField(
        "aviation.FlightLogEntry", on_delete=models.CASCADE,
        related_name="simulator_session",
    )
    logged_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
        blank=True, related_name="simulator_sessions_logged",
    )
    logged_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "aviation_simulator_session"
        ordering = ["-logged_at", "-id"]
        indexes = [
            models.Index(fields=["simulator", "-logged_at"],
                         name="sim_sess_sim_when"),
        ]

    def __str__(self):
        return (f"{self.simulator_id} · booking {self.booking_id} · "
                f"log {self.log_entry_id}")

    @property
    def duration_minutes(self) -> int:
        return self.log_entry.duration_minutes

    @property
    def date(self) -> datetime.date:
        return self.log_entry.date