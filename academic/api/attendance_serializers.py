"""
Serializers for the attendance API.
"""

from decimal import Decimal

from rest_framework import serializers

from academic.models import AttendanceMeeting, AttendancePolicy, AttendanceRecord
from accounts.api.serializers import avatar_url_for


class AttendanceMeetingSerializer(serializers.ModelSerializer):
    marked_count = serializers.IntegerField(read_only=True)
    # Sprint 27 (rows #17–18): what a flight/simulator session credits.
    credited_hours = serializers.FloatField(read_only=True)
    session_type_display = serializers.CharField(source="get_session_type_display", read_only=True)

    class Meta:
        model = AttendanceMeeting
        fields = [
            "id",
            "offering",
            "meeting_date",
            "topic",
            "duration_minutes",
            "notes",
            "session_type",
            "session_type_display",
            "aircraft_type",
            "instructor",
            "credited_hours",
            "records_locked",
            "marked_count",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "records_locked", "created_at", "updated_at"]


class AttendanceRecordSerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(
        source="enrollment.student.get_full_name",
        read_only=True,
    )
    avatar_url = serializers.SerializerMethodField()

    class Meta:
        model = AttendanceRecord
        fields = [
            "id",
            "meeting",
            "enrollment",
            "status",
            "reason",
            "student_name",
            "avatar_url",
            "recorded_at",
            "updated_at",
        ]
        read_only_fields = ["id", "recorded_at", "updated_at"]

    def get_avatar_url(self, obj) -> str:
        return avatar_url_for(obj.enrollment.student)


class AttendancePolicySerializer(serializers.ModelSerializer):
    """Attendance values + grading settings for one offering (§5.3).

    Ranges are enforced here (0–100) as well as in the model so the API
    answers 400 with a field name instead of persisting a nonsensical value.
    """

    present_value = serializers.DecimalField(
        max_digits=5,
        decimal_places=2,
        min_value=Decimal("0"),
        max_value=Decimal("100"),
    )
    late_value = serializers.DecimalField(
        max_digits=5,
        decimal_places=2,
        min_value=Decimal("0"),
        max_value=Decimal("100"),
    )
    absent_value = serializers.DecimalField(
        max_digits=5,
        decimal_places=2,
        min_value=Decimal("0"),
        max_value=Decimal("100"),
    )
    excused_value = serializers.DecimalField(
        max_digits=5,
        decimal_places=2,
        min_value=Decimal("0"),
        max_value=Decimal("100"),
        required=False,
        allow_null=True,
    )
    gradebook_weight = serializers.DecimalField(
        max_digits=5,
        decimal_places=2,
        min_value=Decimal("0"),
        max_value=Decimal("100"),
    )
    grading_scale_name = serializers.CharField(
        source="grading_scale.name",
        read_only=True,
        default=None,
    )

    class Meta:
        model = AttendancePolicy
        fields = [
            "id",
            "present_value",
            "late_value",
            "absent_value",
            "excused_value",
            "include_excused",
            "use_as_grade",
            "gradebook_weight",
            "grading_scale",
            "grading_scale_name",
            "updated_at",
        ]
        read_only_fields = ["id", "updated_at"]
        extra_kwargs = {"grading_scale": {"required": False, "allow_null": True}}

    def validate(self, attrs):
        include_excused = attrs.get(
            "include_excused",
            getattr(self.instance, "include_excused", False),
        )
        excused_value = attrs.get(
            "excused_value",
            getattr(self.instance, "excused_value", None),
        )
        if include_excused and excused_value is None:
            raise serializers.ValidationError(
                {
                    "excused_value": (
                        "Enter an excused value before including excused sessions "
                        "in the calculation."
                    ),
                }
            )
        return attrs


class AttendanceMarkSerializer(serializers.Serializer):
    """One entry of the bulk mark payload."""

    enrollment_id = serializers.IntegerField()
    status = serializers.ChoiceField(choices=AttendanceRecord.STATUS_CHOICES)
    reason = serializers.CharField(
        max_length=255,
        required=False,
        allow_blank=True,
        help_text="Absence/excuse reason (\u00a75.1 'absence reasons').",
    )
