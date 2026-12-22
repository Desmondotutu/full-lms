"""
DRF serializers for Announcement model.
"""
from rest_framework import serializers
from academic.models import Announcement


class AnnouncementSerializer(serializers.ModelSerializer):
    author_name = serializers.CharField(source="author.get_full_name", read_only=True)
    course_code = serializers.CharField(
        source="course_offering.course.code", read_only=True,
    )

    class Meta:
        model = Announcement
        fields = [
            "id", "tenant_wide", "course_offering", "course_code",
            "title", "body", "author", "author_name",
            "is_pinned", "is_published", "published_at",
            "publish_at", "send_email_copy", "notifications_sent_at",
            "created_at", "updated_at",
        ]
        read_only_fields = [
            "id", "author", "published_at", "notifications_sent_at",
            "created_at", "updated_at",
        ]
