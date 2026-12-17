"""
Serializers for the classroom estate (Phase 3, Sprint 13).

DRF never calls ``Model.clean()``, so the model invariants are mirrored here
in ``validate()`` — the platform rule that has held since Sprint 10:

* a booking must end after it starts and stay inside 12 hours;
* a cancelled booking carries its cancellation time, and only one that is
  cancelled may;
* a physical room needs seats, and no room may claim more than 500;
* ``expected_attendance`` must fit the room.
"""

from __future__ import annotations

from django.utils import timezone
from rest_framework import serializers

from operations.classroom_models import Classroom, ClassroomBooking
from operations.instructor_serializers import ClassroomAssignmentSerializer

MAX_BOOKING_HOURS = 12
MAX_CAPACITY = 500


class ClassroomSerializer(serializers.ModelSerializer):
    """The room registry. ``equipment``/``accessibility_features`` are lists."""

    is_virtual = serializers.BooleanField(read_only=True)
    booking_count = serializers.IntegerField(read_only=True, required=False)
    upcoming_count = serializers.IntegerField(read_only=True, required=False)
    equipment = serializers.ListField(
        child=serializers.CharField(max_length=60),
        required=False,
        allow_empty=True,
        help_text="e.g. ['projector', 'hearing_loop']",
    )
    accessibility_features = serializers.ListField(
        child=serializers.CharField(max_length=60),
        required=False,
        allow_empty=True,
        help_text="e.g. ['wheelchair_ramp', 'induction_loop']",
    )

    class Meta:
        model = Classroom
        fields = [
            "id",
            "institution",
            "code",
            "name",
            "room_type",
            "location",
            "capacity",
            "equipment",
            "accessibility_features",
            "is_active",
            "is_virtual",
            "notes",
            "booking_count",
            "upcoming_count",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def validate_capacity(self, value):
        if value < 0:
            raise serializers.ValidationError("Seats cannot be negative.")
        if value > MAX_CAPACITY:
            raise serializers.ValidationError(
                f"A capacity above {MAX_CAPACITY} is a data-entry error."
            )
        return value

    def validate(self, attrs):
        room_type = attrs.get("room_type") or getattr(self.instance, "room_type", "physical")
        capacity = attrs.get("capacity", getattr(self.instance, "capacity", 0))
        if room_type != "virtual" and capacity <= 0:
            raise serializers.ValidationError(
                {"capacity": "A physical room needs a capacity above zero."}
            )
        return attrs


class ClassroomBookingSerializer(serializers.ModelSerializer):
    """A session holding a room, with the fields the calendar view needs."""

    classroom_code = serializers.CharField(source="classroom.code", read_only=True)
    classroom_name = serializers.CharField(source="classroom.name", read_only=True)
    instructor_name = serializers.SerializerMethodField()
    duration_minutes = serializers.IntegerField(read_only=True)
    is_active = serializers.BooleanField(read_only=True)
    session_type_display = serializers.CharField(
        source="get_session_type_display",
        read_only=True,
    )
    # Who is actually attached to the session. Sprint 13 shipped only the
    # single ``instructor`` field, so a coordinator staffing a room had to
    # leave this page to learn who was on the roster. Prefetched by the
    # viewset, so the list endpoint stays one query for the roster too.
    assignments = ClassroomAssignmentSerializer(many=True, read_only=True)

    class Meta:
        model = ClassroomBooking
        fields = [
            "id",
            "classroom",
            "classroom_code",
            "classroom_name",
            "title",
            "session_type",
            "session_type_display",
            "start_at",
            "end_at",
            "course_offering",
            "instructor",
            "instructor_name",
            "expected_attendance",
            "meeting_url",
            "status",
            "notes",
            "duration_minutes",
            "is_active",
            "created_by",
            "created_at",
            "updated_at",
            "cancelled_at",
            "cancelled_by",
            "cancellation_reason",
            "assignments",
        ]
        read_only_fields = [
            "id",
            "created_by",
            "created_at",
            "updated_at",
            "cancelled_at",
            "cancelled_by",
            "cancellation_reason",
        ]

    def get_instructor_name(self, obj) -> str:
        if not obj.instructor_id:
            return ""
        return obj.instructor.get_full_name()

    def validate(self, attrs):
        start_at = attrs.get("start_at") or getattr(self.instance, "start_at", None)
        end_at = attrs.get("end_at") or getattr(self.instance, "end_at", None)
        if not start_at or not end_at:
            return attrs
        if end_at <= start_at:
            raise serializers.ValidationError({"end_at": "A booking must end after it starts."})
        hours = (end_at - start_at).total_seconds() / 3600
        if hours > MAX_BOOKING_HOURS:
            raise serializers.ValidationError(
                {"end_at": f"A single room booking cannot exceed {MAX_BOOKING_HOURS} hours."}
            )

        status_value = attrs.get("status") or getattr(self.instance, "status", "scheduled")
        cancelled_at = getattr(self.instance, "cancelled_at", None)
        if status_value == "cancelled" and cancelled_at is None and self.instance:
            raise serializers.ValidationError(
                {"status": "Set the cancellation time when cancelling a booking."}
            )

        classroom = attrs.get("classroom") or getattr(self.instance, "classroom", None)
        expected = attrs.get(
            "expected_attendance",
            getattr(self.instance, "expected_attendance", 0),
        )
        if classroom is not None and expected and not classroom.fits(expected):
            raise serializers.ValidationError(
                {
                    "expected_attendance": (
                        f"{classroom.code} seats {classroom.capacity}; {expected} expected."
                    )
                }
            )
        return attrs


class AvailabilitySlotSerializer(serializers.Serializer):
    """Read-only shape for one hour of a room's day."""

    hour = serializers.IntegerField()
    start_at = serializers.DateTimeField()
    end_at = serializers.DateTimeField()
    state = serializers.ChoiceField(choices=["free", "in_use"])
    booking = serializers.DictField(required=False, allow_null=True)


class AlternativeSerializer(serializers.Serializer):
    """Read-only shape for a one-click way out of a clash."""

    kind = serializers.ChoiceField(choices=["room", "slot"])
    classroom_id = serializers.IntegerField()
    code = serializers.CharField()
    name = serializers.CharField()
    capacity = serializers.IntegerField()
    location = serializers.CharField(allow_blank=True)
    start_at = serializers.DateTimeField()
    end_at = serializers.DateTimeField()


class DayConflictSerializer(serializers.Serializer):
    """A room holding two overlapping sessions — an audit aid, not a write."""

    classroom_id = serializers.IntegerField()
    code = serializers.CharField()
    earlier = serializers.DictField()
    later = serializers.DictField()


class AvailabilitySerializer(serializers.Serializer):
    """The coordinator's day view for one room."""

    classroom = serializers.DictField()
    date = serializers.DateField()
    bookings = serializers.ListField(child=serializers.DictField())
    slots = AvailabilitySlotSerializer(many=True)
    booked_hours = serializers.FloatField()
    utilisation_percent = serializers.IntegerField()


class BookingCreateSerializer(serializers.Serializer):
    """
    The booking write path. Separate from the model serializer because the
    conflict check lives in the service, and its refusal is a **409** with
    alternatives — not a validation error the UI would render as a dead end.
    """

    classroom_id = serializers.IntegerField()
    title = serializers.CharField(max_length=200)
    start_at = serializers.DateTimeField()
    end_at = serializers.DateTimeField()
    session_type = serializers.ChoiceField(
        choices=ClassroomBooking.SESSION_TYPE_CHOICES,
        default="lecture",
    )
    course_offering_id = serializers.IntegerField(required=False, allow_null=True)
    instructor_id = serializers.IntegerField(required=False, allow_null=True)
    expected_attendance = serializers.IntegerField(required=False, default=0, min_value=0)
    meeting_url = serializers.URLField(required=False, allow_blank=True)
    notes = serializers.CharField(required=False, allow_blank=True)

    def validate(self, attrs):
        if attrs["end_at"] <= attrs["start_at"]:
            raise serializers.ValidationError({"end_at": "A booking must end after it starts."})
        if attrs["start_at"] < timezone.now():
            raise serializers.ValidationError({"start_at": "A room cannot be booked in the past."})
        hours = (attrs["end_at"] - attrs["start_at"]).total_seconds() / 3600
        if hours > MAX_BOOKING_HOURS:
            raise serializers.ValidationError(
                {"end_at": f"A single room booking cannot exceed {MAX_BOOKING_HOURS} hours."}
            )
        return attrs


class CancelBookingSerializer(serializers.Serializer):
    reason = serializers.CharField(required=False, allow_blank=True, default="")
