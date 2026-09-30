"""
DRF serializers for Course Catalog models (TG-2.2).
"""
from rest_framework import serializers
from academic.models import (
    Course, CourseOffering, CourseModule, ContentItem, CourseVersion,
)


class CourseSerializer(serializers.ModelSerializer):
    class Meta:
        model = Course
        fields = [
            "id", "institution", "department", "code", "title",
            "description", "learning_objectives", "credits", "level",
            "grading_scale", "is_active", "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]


class CourseListSerializer(serializers.ModelSerializer):
    """Compact representation for list views."""
    institution_name = serializers.CharField(source="institution.name", read_only=True)
    department_name = serializers.CharField(source="department.name", read_only=True)

    class Meta:
        model = Course
        fields = [
            "id", "code", "title", "credits", "level",
            "institution_name", "department_name", "is_active",
        ]


class CourseOfferingSerializer(serializers.ModelSerializer):
    course_code = serializers.CharField(source="course.code", read_only=True)
    course_title = serializers.CharField(source="course.title", read_only=True)
    term_name = serializers.CharField(source="term.name", read_only=True)
    enrollment_count = serializers.IntegerField(read_only=True)
    # Self-enrollment flags (row #12) — the access code itself is never exposed
    requires_access_code = serializers.SerializerMethodField()

    def get_requires_access_code(self, obj) -> bool:
        return bool((obj.access_code or "").strip())

    class Meta:
        model = CourseOffering
        fields = [
            "id", "course", "course_code", "course_title", "term", "term_name",
            "section", "instructor", "status", "capacity", "waitlist_capacity",
            "schedule_days", "schedule_start_time", "schedule_end_time",
            "location", "banner_image", "self_enrollment_enabled",
            "requires_access_code", "enrollment_count", "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]


class CourseModuleSerializer(serializers.ModelSerializer):
    content_count = serializers.SerializerMethodField()

    class Meta:
        model = CourseModule
        fields = [
            "id", "course", "title", "description", "order",
            "is_required", "is_published", "release_at", "hide_at", "appearance",
            "content_count", "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def get_content_count(self, obj):
        return obj.content_items.count()


class ContentItemSerializer(serializers.ModelSerializer):
    content_url = serializers.SerializerMethodField()
    content_text = serializers.SerializerMethodField()

    class Meta:
        model = ContentItem
        fields = [
            "id", "module", "title", "content_type", "content_url",
            "content_text", "order", "duration_minutes",
            "is_published", "release_at", "hide_at", "is_formative",
            "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def get_content_url(self, obj):
        if obj.content_type == "video_embed" or obj.content_type == "video_link":
            return obj.video_url or ""
        if obj.content_type == "link":
            return obj.external_url or ""
        if obj.content_type == "document" and obj.document:
            try:
                return obj.document.url
            except Exception:
                return ""
        return ""

    def get_content_text(self, obj):
        if obj.content_type in ("rich_text", "document", "activity"):
            return obj.body or ""
        return ""


class CourseVersionSerializer(serializers.ModelSerializer):
    changed_by_name = serializers.CharField(
        source="created_by.get_full_name", read_only=True,
    )

    class Meta:
        model = CourseVersion
        fields = [
            "id", "course", "version_number", "state", "review_notes",
            "snapshot", "created_by", "changed_by_name",
            "published_at", "archived_at", "created_at",
        ]
        read_only_fields = ["id", "created_at"]
