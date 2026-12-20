"""
DRF serializers for Gradebook models (TG-2.4).
"""
from rest_framework import serializers

from accounts.api.serializers import avatar_url_for
from academic.models import (
    AssessmentComponent, GradeCategory, GradebookSettings, GradeHistory,
    ScoreEntry, GradeRecord, GradingScale, GradePoint,
)


class AssessmentComponentSerializer(serializers.ModelSerializer):
    class Meta:
        model = AssessmentComponent
        fields = [
            "id", "course_offering", "name", "description",
            "max_score", "weight", "order",
            "category", "hidden", "is_extra_credit",
            "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]


class ScoreEntrySerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(
        source="student.get_full_name", read_only=True
    )
    avatar_url = serializers.SerializerMethodField()
    component_name = serializers.CharField(
        source="component.name", read_only=True
    )

    class Meta:
        model = ScoreEntry
        fields = [
            "id", "student", "student_name", "avatar_url", "component", "component_name",
            "earned_score", "status", "notes",
            "raw_earned_score", "is_overridden", "override_reason",
            "is_excluded", "is_locked", "is_hidden",
            "is_moderated", "moderated_by", "moderated_at",
            "graded_by", "graded_at", "created_at", "updated_at",
        ]
        read_only_fields = [
            "id", "moderated_at", "graded_at", "created_at", "updated_at",
        ]

    def get_avatar_url(self, obj) -> str:
        return avatar_url_for(obj.student)


class GradeCategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = GradeCategory
        fields = [
            "id", "course_offering", "parent", "name", "aggregation",
            "weight", "keep_highest", "drop_lowest", "aggregate_only_graded",
            "hidden", "order", "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]


class GradebookSettingsSerializer(serializers.ModelSerializer):
    class Meta:
        model = GradebookSettings
        fields = ["id", "course_offering", "aggregation", "updated_at"]
        read_only_fields = ["id", "updated_at"]


class GradeHistorySerializer(serializers.ModelSerializer):
    changed_by_name = serializers.SerializerMethodField()

    class Meta:
        model = GradeHistory
        fields = [
            "id", "course_offering", "student", "component", "action",
            "old_score", "new_score", "old_status", "new_status",
            "reason", "changed_by", "changed_by_name", "created_at",
        ]
        read_only_fields = fields

    def get_changed_by_name(self, obj):
        return obj.changed_by.get_full_name() if obj.changed_by else None


class GradeRecordSerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(
        source="student.get_full_name", read_only=True
    )
    avatar_url = serializers.SerializerMethodField()
    course_code = serializers.CharField(
        source="course_offering.course.code", read_only=True
    )

    class Meta:
        model = GradeRecord
        fields = [
            "id", "student", "student_name", "avatar_url", "course_offering",
            "course_code", "total_score", "letter_grade",
            "grading_scale_name", "state", "version",
            "corrected_from", "correction_reason",
            "published_at", "published_by",
            "created_at", "updated_at",
        ]
        read_only_fields = [
            "id", "published_at", "created_at", "updated_at",
        ]

    def get_avatar_url(self, obj) -> str:
        return avatar_url_for(obj.student)


class GradePointSerializer(serializers.ModelSerializer):
    class Meta:
        model = GradePoint
        fields = [
            "id", "grading_scale", "letter_grade", "grade_point",
            "min_percentage", "max_percentage", "sort_order",
        ]


class GradingScaleSerializer(serializers.ModelSerializer):
    grade_points = GradePointSerializer(many=True, read_only=True)

    class Meta:
        model = GradingScale
        fields = [
            "id", "institution", "name", "description",
            "scale_type", "is_default", "grade_points",
            "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]
