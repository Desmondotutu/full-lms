"""
DRF serializers for Sprint 10 — scheduling & resource management.

DRF never calls ``Model.clean()``, so every invariant the booking model
states is mirrored here (same pattern as ``SyllabusVersionSerializer``):
a refusal must be an answer, not a stack trace.
"""

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from aviation.models import DutyTimePolicy, ResourceBooking


class ResourceBookingSerializer(serializers.ModelSerializer):
    # Method fields, not dotted sources: student/instructor/aircraft_type
    # are all nullable (a ground lesson has no aircraft, an instructor-only
    # slot has no student) and a dotted source raises on None.
    student_email = serializers.SerializerMethodField()
    instructor_email = serializers.SerializerMethodField()
    aircraft_type_code = serializers.SerializerMethodField()
    duration_minutes = serializers.IntegerField(read_only=True)
    student_name = serializers.SerializerMethodField()
    instructor_name = serializers.SerializerMethodField()

    class Meta:
        model = ResourceBooking
        fields = [
            "id",
            "institution",
            "booking_type",
            "aircraft_type",
            "tail_number",
            "student",
            "instructor",
            "stage",
            "start_at",
            "end_at",
            "purpose",
            "status",
            "notes",
            "created_by",
            "created_at",
            "updated_at",
            "student_email",
            "instructor_email",
            "aircraft_type_code",
            "student_name",
            "instructor_name",
            "duration_minutes",
        ]
        read_only_fields = [
            "id",
            "institution",
            "created_by",
            "created_at",
            "updated_at",
        ]

    @staticmethod
    def _name(user) -> str:
        if user is None:
            return ""
        full = f"{user.first_name} {user.last_name}".strip()
        return full or user.email

    @staticmethod
    def _email(user) -> str:
        return getattr(user, "email", "") or ""

    def get_student_name(self, obj) -> str:
        return self._name(obj.student)

    def get_instructor_name(self, obj) -> str:
        return self._name(obj.instructor)

    def get_student_email(self, obj) -> str:
        return self._email(obj.student)

    def get_instructor_email(self, obj) -> str:
        return self._email(obj.instructor)

    def get_aircraft_type_code(self, obj) -> str:
        return getattr(obj.aircraft_type, "code", "") or ""

    def validate(self, attrs):
        # Mirror ResourceBooking.clean() — merge instance state first.
        # Capture the pre-edit status before any setattr below mutates it
        # (self.instance and booking are the same object).
        original_status = self.instance.status if self.instance else None
        booking = self.instance or ResourceBooking()
        for f in (
            "booking_type",
            "aircraft_type",
            "tail_number",
            "student",
            "instructor",
            "stage",
            "start_at",
            "end_at",
            "status",
        ):
            if f in attrs:
                setattr(booking, f, attrs[f])
            elif self.instance is not None:
                setattr(booking, f, getattr(self.instance, f))
        if self.instance is None:
            booking.status = attrs.get("status", "scheduled")
        try:
            booking.clean()
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.messages)
        # A cancelled or completed booking is history: it can only be
        # reopened (status=scheduled), never silently mutated — the reopen
        # itself then re-runs the scheduling gates in the view, so a slot
        # taken in the meantime is still refused.
        if original_status in ("cancelled", "completed"):
            reopening = set(attrs.keys()) == {"status"} and attrs.get("status") == "scheduled"
            if not reopening:
                raise serializers.ValidationError(
                    f"This booking is {original_status}; only a "
                    "reopen (status=scheduled) is allowed."
                )
        return attrs


class DutyTimePolicySerializer(serializers.ModelSerializer):
    class Meta:
        model = DutyTimePolicy
        fields = [
            "id",
            "institution",
            "name",
            "authority",
            "max_flight_hours_day",
            "max_flight_hours_week",
            "max_consecutive_days",
            "warn_at_percent",
            "hard_block",
            "is_active",
            "created_by",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_by", "created_at", "updated_at"]

    def validate(self, attrs):
        policy = self.instance or DutyTimePolicy()
        for f in (
            "institution",
            "name",
            "authority",
            "max_flight_hours_day",
            "max_flight_hours_week",
            "max_consecutive_days",
            "warn_at_percent",
            "hard_block",
            "is_active",
        ):
            if f in attrs:
                setattr(policy, f, attrs[f])
            elif self.instance is not None:
                setattr(policy, f, getattr(self.instance, f))
        if self.instance is None and "institution" not in attrs:
            raise serializers.ValidationError(
                "institution is required when creating a duty policy."
            )
        try:
            policy.clean()
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.messages)
        return attrs
