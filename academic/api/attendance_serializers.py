"""
Serializers for the attendance API.
"""
from rest_framework import serializers

from academic.models import AttendanceMeeting, AttendanceRecord


class AttendanceMeetingSerializer(serializers.ModelSerializer):
    marked_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = AttendanceMeeting
        fields = [
            "id", "offering", "meeting_date", "topic", "notes",
            "records_locked", "marked_count", "created_at", "updated_at",
        ]
        read_only_fields = ["id", "records_locked", "created_at", "updated_at"]


class AttendanceRecordSerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(
        source="enrollment.student.get_full_name", read_only=True,
    )

    class Meta:
        model = AttendanceRecord
        fields = [
            "id", "meeting", "enrollment", "status", "student_name",
            "recorded_at", "updated_at",
        ]
        read_only_fields = ["id", "recorded_at", "updated_at"]


class AttendanceMarkSerializer(serializers.Serializer):
    """One entry of the bulk mark payload."""

    enrollment_id = serializers.IntegerField()
    status = serializers.ChoiceField(choices=AttendanceRecord.STATUS_CHOICES)
