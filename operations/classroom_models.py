"""
Classroom registry and room bookings (Phase 3, Sprint 13 — §3.5).

The physical/virtual classroom estate and the sessions that occupy it.
Bookings are conflict-checked: two sessions cannot hold the same room at the
same time, and the refusal carries alternative rooms and free slots — the
same "a dispatcher cannot act on 'no' alone" stance as the aviation
scheduling engine (Sprint 10).
"""

from __future__ import annotations

import logging

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

logger = logging.getLogger(__name__)


def can_use_virtual_classroom() -> bool:
    """Check if virtual classrooms are enabled (D8 decision)."""
    try:
        from core_platform.models import get_setting

        setting = get_setting("virtual_classroom_enabled", {"enabled": False})
        return setting.get("enabled", False)
    except Exception:
        return False


class Classroom(models.Model):
    """
    One bookable room. ``room_type`` distinguishes a physical room from a
    virtual one, because a hybrid room is booked exactly like a physical one
    but has no physical capacity constraint.
    """

    ROOM_TYPE_CHOICES = [
        ("physical", "Physical room"),
        ("virtual", "Virtual classroom"),
        ("hybrid", "Hybrid room (physical + streaming)"),
    ]

    institution = models.ForeignKey(
        "academic.Institution",
        on_delete=models.CASCADE,
        related_name="classrooms",
    )
    code = models.CharField(
        max_length=20,
        help_text="Room code as it appears on the door, e.g. B-204.",
    )
    name = models.CharField(max_length=120)
    room_type = models.CharField(
        max_length=12,
        choices=ROOM_TYPE_CHOICES,
        default="physical",
    )
    location = models.CharField(
        max_length=160,
        blank=True,
        help_text="Building, floor, campus.",
    )
    capacity = models.PositiveIntegerField(
        default=20,
        help_text="Seats. Zero for a virtual room.",
    )
    equipment = models.JSONField(
        default=list,
        blank=True,
        help_text="e.g. ['projector', 'whiteboard', 'hearing_loop'].",
    )
    accessibility_features = models.JSONField(
        default=list,
        blank=True,
        help_text="e.g. ['wheelchair_ramp', 'accessible_desk', 'induction_loop'].",
    )
    is_active = models.BooleanField(default=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "operations_classroom"
        ordering = ["code", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=["institution", "code"],
                name="uniq_classroom_code_per_institution",
            ),
        ]

    def __str__(self):
        return f"{self.code} · {self.name}"

    @property
    def is_virtual(self) -> bool:
        return self.room_type == "virtual"

    def can_be_booked(self) -> bool:
        """Virtual classrooms can only be booked if D8 allows them."""
        return not (self.is_virtual and not can_use_virtual_classroom())

    def fits(self, headcount: int) -> bool:
        """A virtual room fits anyone; a physical one has seats."""
        if self.is_virtual:
            return True
        return headcount <= self.capacity

    def clean(self):
        if self.room_type != "virtual" and self.capacity <= 0:
            raise ValidationError("A physical room needs a capacity above zero.")
        if self.capacity > 500:
            raise ValidationError("A capacity above 500 is a data-entry error.")


class ClassroomBooking(models.Model):
    """
    A session holding a room. Only ``scheduled`` holds the slot — cancelled
    and completed bookings release it, exactly as in the aviation engine.
    """

    SESSION_TYPE_CHOICES = [
        ("lecture", "Lecture"),
        ("exam", "Examination"),
        ("simulator_briefing", "Simulator briefing"),
        ("group", "Group session"),
        ("live_online", "Live online session"),
        ("practical", "Practical / workshop"),
        ("tutorial", "Tutorial"),
    ]
    STATUS_CHOICES = [
        ("scheduled", "Scheduled"),
        ("cancelled", "Cancelled"),
        ("completed", "Completed"),
    ]

    classroom = models.ForeignKey(
        Classroom,
        on_delete=models.CASCADE,
        related_name="bookings",
    )
    title = models.CharField(max_length=200)
    session_type = models.CharField(
        max_length=20,
        choices=SESSION_TYPE_CHOICES,
        default="lecture",
    )
    start_at = models.DateTimeField()
    end_at = models.DateTimeField()

    course_offering = models.ForeignKey(
        "academic.CourseOffering",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="classroom_bookings",
    )
    instructor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="classroom_bookings_taught",
    )
    expected_attendance = models.PositiveIntegerField(default=0)
    meeting_url = models.URLField(
        blank=True,
        help_text="For live online / hybrid sessions.",
    )
    status = models.CharField(
        max_length=12,
        choices=STATUS_CHOICES,
        default="scheduled",
    )
    notes = models.TextField(blank=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="classroom_bookings_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="classroom_bookings_cancelled",
    )
    cancellation_reason = models.TextField(blank=True)

    class Meta:
        db_table = "operations_classroom_booking"
        ordering = ["-start_at"]
        indexes = [
            models.Index(fields=["classroom", "start_at"], name="op_room_booking_when"),
            models.Index(fields=["status", "start_at"], name="op_booking_status_when"),
        ]

    def __str__(self):
        return f"{self.title} ({self.start_at:%Y-%m-%d %H:%M}–{self.end_at:%H:%M})"

    @property
    def duration_minutes(self) -> int:
        return int((self.end_at - self.start_at).total_seconds() // 60)

    @property
    def is_active(self) -> bool:
        return self.status == "scheduled"

    def overlaps(self, other: ClassroomBooking) -> bool:
        """Half-open intervals: 10:00–11:00 and 11:00–12:00 do not clash."""
        return self.start_at < other.end_at and other.start_at < self.end_at

    def clean(self):
        if self.end_at <= self.start_at:
            raise ValidationError("A booking must end after it starts.")
        if self.start_at and self.end_at:
            hours = self.duration_minutes / 60
            if hours > 12:
                raise ValidationError("A single room booking cannot exceed 12 hours.")
        if (self.status == "cancelled") != (self.cancelled_at is not None):
            raise ValidationError(
                "A cancelled booking needs its cancellation time, and only a "
                "cancelled booking may carry one."
            )

    def cancel(self, actor, reason: str = "") -> None:
        self.status = "cancelled"
        self.cancelled_at = timezone.now()
        self.cancelled_by = actor
        self.cancellation_reason = reason
        self.save(
            update_fields=[
                "status",
                "cancelled_at",
                "cancelled_by",
                "cancellation_reason",
                "updated_at",
            ]
        )
        _emit_cancelled(self)


def _emit_cancelled(booking: ClassroomBooking) -> None:
    """Fire the §4.7 ``booking.cancelled`` event (best-effort: a webhook
    fault must never roll back a cancellation that already saved)."""
    try:
        from connectors.dispatch import emit

        emit(
            "booking.cancelled",
            {
                "booking_id": booking.pk,
                "resource": booking.classroom.code,
                "title": booking.title,
                "start_at": booking.start_at.isoformat(),
                "end_at": booking.end_at.isoformat(),
                "instructor": (booking.instructor.get_full_name() if booking.instructor_id else ""),
                "expected_attendance": booking.expected_attendance,
                "status": booking.status,
                "cancellation_reason": booking.cancellation_reason,
                "cancelled_at": (
                    booking.cancelled_at.isoformat() if booking.cancelled_at else None
                ),
                "cancelled_by": (booking.cancelled_by.email if booking.cancelled_by_id else None),
            },
            event_id=f"booking-cancelled-{booking.pk}",
        )
    except Exception:  # noqa: BLE001 — outbound side effects never crash the write
        logger.exception("booking cancellation webhook emit failed")
