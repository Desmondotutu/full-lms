"""
Serializers for the attendance API.
"""
from rest_framework import serializers

from accounts.api.serializers import avatar_url_for
from academic.models import AttendanceMeeting, AttendanceRecord


class AttendanceMeetingSerializer(serializers.ModelSerializer):
    marked_count = serializers.IntegerField(read_only=True)
    # Sprint 27 (rows #17–18): what a flight/simulator session credits.
    credited_hours = serializers.FloatField(read_only=True)
    session_type_display = serializers.CharField(
        source="get_session_type_display", read_only=True)

    class Meta:
        model = AttendanceMeeting
        fields = [
            "id", "offering", "meeting_date", "topic", "duration_minutes",
            "notes", "session_type", "session_type_display",
            "aircraft_type", "instructor", "credited_hours",
            "records_locked", "marked_count", "created_at", "updated_at",
        ]
        read_only_fields = ["id", "records_locked", "created_at", "updated_at"]


class AttendanceRecordSerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(
        source="enrollment.student.get_full_name", read_only=True,
    )
    avatar_url = serializers.SerializerMethodField()

    class Meta:
        model = AttendanceRecord
        fields = [
            "id", "meeting", "enrollment", "status", "reason",
            "student_name", "avatar_url",
            "recorded_at", "updated_at",
        ]
        read_only_fields = ["id", "recorded_at", "updated_at"]

    def get_avatar_url(self, obj) -> str:
        return avatar_url_for(obj.enrollment.student)


class AttendanceMarkSerializer(serializers.Serializer):
    """One entry of the bulk mark payload."""

    enrollment_id = serializers.IntegerField()
    status = serializers.ChoiceField(choices=AttendanceRecord.STATUS_CHOICES)
    reason = serializers.CharField(
        max_length=255, required=False, allow_blank=True,
        help_text="Absence/excuse reason (\u00a75.1 'absence reasons').",
    )
