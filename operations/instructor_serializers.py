"""
Serializers for instructor availability and assignment (Phase 3, Sprint 14).

As everywhere in this project, DRF never calls ``Model.clean()``, so the
invariants are mirrored in ``validate()``: a window must end after it starts,
an absence must end after it starts, and a weekday outside 0–6 is a typing
accident rather than a real day.
"""

from __future__ import annotations

from rest_framework import serializers

from accounts.models import CustomUser
from operations.instructor_models import (
    ClassroomInstructorAssignment,
    InstructorAbsence,
    InstructorAvailabilityWindow,
)

WEEKDAY_NAMES = [
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
]
MAX_ABSENCE_DAYS = 60


class DayField(serializers.Field):
    """
    A weekday as either a name ("Tuesday") or an index (0–6), stored as the
    index.

    Its own field rather than ``CharField`` + ``validate_weekday`` because a
    ``CharField`` would render the stored ``1`` back as ``"1"``, and an
    ``IntegerField`` would reject ``"Tuesday"`` in its own validation before
    any method validator ran. This accepts both on the way in and answers
    with the integer both ways.
    """

    default_error_messages = {
        "invalid": "Unknown day “{value}”. Use a name or 0–6.",
        "range": "Weekday must be 0 (Monday) to 6 (Sunday).",
    }

    def to_internal_value(self, value):
        if isinstance(value, bool):
            self.fail("invalid", value=value)
        if isinstance(value, int):
            index = value
        else:
            text = str(value).strip()
            index = next(
                (
                    i
                    for i, name in enumerate(WEEKDAY_NAMES)
                    if text.lower() in (name.lower(), name[:3].lower())
                ),
                None,
            )
            if index is None:
                try:
                    index = int(text)
                except (TypeError, ValueError):
                    self.fail("invalid", value=value)
        if not 0 <= index <= 6:
            self.fail("range")
        return index

    def to_representation(self, value):
        return int(value)


class InstructorAvailabilityWindowSerializer(serializers.ModelSerializer):
    """
    A declared weekly window.

    ``weekday`` accepts the day *name* as well as the index, because a
    coordinator entering a Tuesday window should not have to remember that
    Tuesday is 1.
    """

    weekday_name = serializers.CharField(
        source="get_weekday_display",
        read_only=True,
        default=None,
    )
    minutes = serializers.IntegerField(read_only=True)
    declared_by_name = serializers.SerializerMethodField()
    is_for_coordinator = serializers.SerializerMethodField()
    # Optional on purpose: an instructor declaring their own hours omits it
    # and the view fills in the request user. DRF would otherwise infer
    # `required=True` from the non-nullable FK and reject the common case.
    instructor = serializers.PrimaryKeyRelatedField(
        queryset=CustomUser.objects.all(),
        required=False,
        allow_null=True,
    )
    # Accepts "Tuesday" or 1; renders as 1. See DayField.
    weekday = DayField(required=False)

    class Meta:
        model = InstructorAvailabilityWindow
        fields = [
            "id",
            "instructor",
            "weekday",
            "weekday_name",
            "start_time",
            "end_time",
            "preference",
            "effective_from",
            "effective_to",
            "note",
            "is_active",
            "minutes",
            "declared_by",
            "declared_by_name",
            "declared_on_behalf",
            "is_for_coordinator",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "declared_by",
            "declared_on_behalf",
            "created_at",
            "updated_at",
        ]

    def get_declared_by_name(self, obj) -> str:
        if not obj.declared_by_id:
            return ""
        return f"{obj.declared_by.get_full_name()}".strip() or obj.declared_by.email

    def get_is_for_coordinator(self, obj) -> bool:
        """True when a coordinator entered this on the instructor's behalf."""
        return bool(obj.declared_on_behalf)

    def validate(self, attrs):
        start_time = attrs.get("start_time") or getattr(self.instance, "start_time", None)
        end_time = attrs.get("end_time") or getattr(self.instance, "end_time", None)
        if start_time and end_time and end_time <= start_time:
            raise serializers.ValidationError(
                {"end_time": "An availability window must end after it starts."}
            )
        effective_from = attrs.get("effective_from") or getattr(
            self.instance, "effective_from", None
        )
        effective_to = attrs.get("effective_to") or getattr(self.instance, "effective_to", None)
        if effective_from and effective_to and effective_to < effective_from:
            raise serializers.ValidationError(
                {"effective_to": "The window cannot end before it begins."}
            )
        return attrs


class InstructorAbsenceSerializer(serializers.ModelSerializer):
    category_display = serializers.CharField(
        source="get_category_display",
        read_only=True,
    )
    substitute_name = serializers.SerializerMethodField()
    duration_hours = serializers.SerializerMethodField()

    class Meta:
        model = InstructorAbsence
        fields = [
            "id",
            "instructor",
            "start_at",
            "end_at",
            "category",
            "category_display",
            "reason",
            "status",
            "substitute",
            "substitute_name",
            "duration_hours",
            "approved_by",
            "created_by",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "approved_by", "created_by", "created_at", "updated_at"]

    def get_substitute_name(self, obj) -> str:
        if not obj.substitute_id:
            return ""
        return obj.substitute.get_full_name() or obj.substitute.email

    def get_duration_hours(self, obj) -> float:
        if not obj.start_at or not obj.end_at:
            return 0.0
        return round((obj.end_at - obj.start_at).total_seconds() / 3600, 2)

    def validate(self, attrs):
        start_at = attrs.get("start_at") or getattr(self.instance, "start_at", None)
        end_at = attrs.get("end_at") or getattr(self.instance, "end_at", None)
        if start_at and end_at:
            if end_at <= start_at:
                raise serializers.ValidationError(
                    {"end_at": "An absence must end after it starts."}
                )
            days = (end_at - start_at).days
            if days > MAX_ABSENCE_DAYS:
                raise serializers.ValidationError(
                    {
                        "end_at": (
                            f"An absence longer than {MAX_ABSENCE_DAYS} days "
                            "belongs in the HR system, not as a scheduling block."
                        )
                    }
                )
        return attrs


class ClassroomAssignmentSerializer(serializers.ModelSerializer):
    instructor_name = serializers.SerializerMethodField()
    instructor_role = serializers.CharField(source="instructor.role", read_only=True)
    assigned_by_name = serializers.SerializerMethodField()
    start_at = serializers.DateTimeField(read_only=True)
    end_at = serializers.DateTimeField(read_only=True)

    class Meta:
        model = ClassroomInstructorAssignment
        fields = [
            "id",
            "booking",
            "instructor",
            "instructor_name",
            "instructor_role",
            "role",
            "assigned_by",
            "assigned_by_name",
            "assigned_at",
            "start_at",
            "end_at",
        ]
        read_only_fields = ["id", "assigned_by", "assigned_at"]

    def get_instructor_name(self, obj) -> str:
        return obj.instructor.get_full_name() or obj.instructor.email

    def get_assigned_by_name(self, obj) -> str:
        if not obj.assigned_by_id:
            return ""
        return obj.assigned_by.get_full_name() or obj.assigned_by.email


class AssignmentRequestSerializer(serializers.Serializer):
    """
    The write path for staffing a session.

    The booking comes from the URL (``/classroom-bookings/{id}/assign/``)
    and is not repeated in the body — one source of truth for which session
    is being staffed, and no way for the two to disagree.

    ``enforce_declaration`` is a request-level switch rather than a
    permission: working outside a declared window is usually legitimate, so
    the caller decides whether it is a warning or a refusal.
    """

    instructor = serializers.IntegerField()
    role = serializers.ChoiceField(
        choices=ClassroomInstructorAssignment.ROLE_CHOICES,
        default="lead",
    )
    enforce_declaration = serializers.BooleanField(required=False, default=False)


class AvailabilityWindowRequestSerializer(serializers.Serializer):
    """Declaring availability, or editing it on an instructor's behalf."""

    instructor = serializers.IntegerField(required=False)
    weekday = serializers.IntegerField()
    start_time = serializers.TimeField()
    end_time = serializers.TimeField()
    preference = serializers.ChoiceField(
        choices=InstructorAvailabilityWindow.PREFERENCE_CHOICES,
        default="available",
    )
    effective_from = serializers.DateField(required=False)
    effective_to = serializers.DateField(required=False, allow_null=True)
    note = serializers.CharField(required=False, allow_blank=True, default="")

    def validate(self, attrs):
        if attrs["end_time"] <= attrs["start_time"]:
            raise serializers.ValidationError(
                {"end_time": "An availability window must end after it starts."}
            )
        if not 0 <= attrs["weekday"] <= 6:
            raise serializers.ValidationError(
                {"weekday": "Weekday must be 0 (Monday) to 6 (Sunday)."}
            )
        return attrs


class AbsenceRequestSerializer(serializers.Serializer):
    instructor = serializers.IntegerField()
    start_at = serializers.DateTimeField()
    end_at = serializers.DateTimeField()
    category = serializers.ChoiceField(
        choices=InstructorAbsence.CATEGORY_CHOICES,
        default="leave",
    )
    reason = serializers.CharField(required=False, allow_blank=True, default="")
    status = serializers.ChoiceField(
        choices=InstructorAbsence.STATUS_CHOICES,
        default="approved",
    )
    substitute = serializers.IntegerField(required=False, allow_null=True)

    def validate(self, attrs):
        if attrs["end_at"] <= attrs["start_at"]:
            raise serializers.ValidationError({"end_at": "An absence must end after it starts."})
        return attrs


class InstructorStatusSerializer(serializers.Serializer):
    """Read-only shape of one row on the live board."""

    user_id = serializers.IntegerField()
    name = serializers.CharField()
    status = serializers.ChoiceField(
        choices=[
            "in_session",
            "on_leave",
            "available",
            "preferred",
            "unavailable",
        ],
    )
    label = serializers.CharField()
    detail = serializers.CharField(allow_blank=True)
    until = serializers.DateTimeField(allow_null=True, required=False)
    declared_today = serializers.ListField(child=serializers.DictField())


class CommitmentSerializer(serializers.Serializer):
    source = serializers.CharField()
    label = serializers.CharField()
    reference = serializers.CharField(allow_blank=True)
    start_at = serializers.DateTimeField()
    end_at = serializers.DateTimeField()
    claims_duty = serializers.BooleanField()


class RefusalSerializer(serializers.Serializer):
    """The 409 body: what clashes, and who else is free."""

    code = serializers.CharField()
    detail = serializers.CharField()
    clashes = serializers.ListField(child=serializers.DictField())
    absence = serializers.DictField(allow_null=True, required=False)
    outside_declaration = serializers.BooleanField()
    duty_warnings = serializers.ListField(child=serializers.DictField())
    alternatives = serializers.ListField(child=serializers.DictField())


class FreeInstructorSerializer(serializers.Serializer):
    user_id = serializers.IntegerField()
    name = serializers.CharField()
    role = serializers.CharField()
    declared = serializers.BooleanField()
