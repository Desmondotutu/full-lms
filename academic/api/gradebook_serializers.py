"""
DRF serializers for Gradebook models (TG-2.4).
"""
from rest_framework import serializers
from academic.models import (
    AssessmentComponent, ScoreEntry, GradeRecord, GradingScale, GradePoint,
)


class AssessmentComponentSerializer(serializers.ModelSerializer):
    class Meta:
        model = AssessmentComponent
        fields = [
            "id", "course_offering", "name", "description",
            "max_score", "weight", "order",
            "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]


class ScoreEntrySerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(
        source="student.get_full_name", read_only=True
    )
    component_name = serializers.CharField(
        source="component.name", read_only=True
    )

    class Meta:
        model = ScoreEntry
        fields = [
            "id", "student", "student_name", "component", "component_name",
            "earned_score", "status", "notes",
            "is_moderated", "moderated_by", "moderated_at",
            "graded_by", "graded_at", "created_at", "updated_at",
        ]
        read_only_fields = [
            "id", "moderated_at", "graded_at", "created_at", "updated_at",
        ]


class GradeRecordSerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(
        source="student.get_full_name", read_only=True
    )
    course_code = serializers.CharField(
        source="course_offering.course.code", read_only=True
    )

    class Meta:
        model = GradeRecord
        fields = [
            "id", "student", "student_name", "course_offering",
            "course_code", "total_score", "letter_grade",
            "grading_scale_name", "state", "version",
            "corrected_from", "correction_reason",
            "published_at", "published_by",
            "created_at", "updated_at",
        ]
        read_only_fields = [
            "id", "published_at", "created_at", "updated_at",
        ]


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
