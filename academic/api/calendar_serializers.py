"""
DRF serializers for Calendar events (TG-2.5.3).
"""

from rest_framework import serializers

from academic.models import CalendarEvent


class CalendarEventSerializer(serializers.ModelSerializer):
    created_by_name = serializers.CharField(source="created_by.get_full_name", read_only=True)
    course_code = serializers.CharField(source="course_offering.course.code", read_only=True)

    class Meta:
        model = CalendarEvent
        fields = [
            "id",
            "title",
            "description",
            "event_type",
            "color",
            "start_datetime",
            "end_datetime",
            "all_day",
            "is_recurring",
            "recurrence_rule",
            "tenant_wide",
            "course_offering",
            "course_code",
            "target_role",
            "created_by",
            "created_by_name",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]


class CalendarEventListSerializer(serializers.ModelSerializer):
    """Compact serializer for list view (calendar grid)."""

    course_code = serializers.CharField(source="course_offering.course.code", read_only=True)

    class Meta:
        model = CalendarEvent
        fields = [
            "id",
            "title",
            "event_type",
            "color",
            "start_datetime",
            "end_datetime",
            "all_day",
            "tenant_wide",
            "course_offering",
            "course_code",
            "target_role",
        ]
