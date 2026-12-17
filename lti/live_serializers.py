"""
Serializers for the live classroom (Phase 3, Sprint 17).

Loose where the service owns the vocabulary and tight where the database
does. A scheduling request carries free text and a duration the service has
opinions about, so those stay ``CharField``/``IntegerField`` and the engine
refuses with a coded 409 rather than DRF answering a bare 400 with no
``code`` at all. Foreign keys stay real fields: pointing a class at an
offering that does not exist is the database's business, not a string's.
"""

from rest_framework import serializers

from .models_live import LiveRecording, LiveSession


class ScheduleSessionSerializer(serializers.Serializer):
    """Body for ``POST /api/live-sessions``."""

    course_offering = serializers.IntegerField(min_value=1)
    provider = serializers.CharField(max_length=32)
    title = serializers.CharField(max_length=200)
    starts_at = serializers.DateTimeField()
    duration_minutes = serializers.IntegerField(min_value=1, max_value=600)
    agenda = serializers.CharField(required=False, allow_blank=True, default="")
    student_recording_access = serializers.BooleanField(required=False, default=False)


class RecordingUploadSerializer(serializers.Serializer):
    """Body for attaching a recording that was produced outside the platform."""

    title = serializers.CharField(max_length=200, required=False, allow_blank=True, default="")
    provider_recording_id = serializers.CharField(
        max_length=255,
        required=False,
        allow_blank=True,
        default="",
    )
    duration_seconds = serializers.IntegerField(required=False, min_value=0, default=0)
    available_at = serializers.DateTimeField(required=False, allow_null=True)
    file = serializers.FileField(required=False, allow_null=True)


class RecordingSerializer(serializers.ModelSerializer):
    class Meta:
        model = LiveRecording
        fields = [
            "id",
            "session",
            "title",
            "provider_recording_id",
            "duration_seconds",
            "size_bytes",
            "mime_type",
            "state",
            "available_at",
            "created_at",
        ]
        read_only_fields = ["id", "session", "created_at", "size_bytes", "mime_type"]


class SessionSerializer(serializers.ModelSerializer):
    """Read-only projection; the shape comes from ``services_live.session_view``."""

    class Meta:
        model = LiveSession
        fields = [
            "id",
            "course_offering",
            "provider",
            "title",
            "agenda",
            "starts_at",
            "ends_at",
            "status",
            "join_url",
        ]
        read_only_fields = fields
