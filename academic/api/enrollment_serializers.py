"""
DRF serializers for Enrollment models (TG-2.3).
"""
from rest_framework import serializers

from accounts.api.serializers import avatar_url_for
from academic.models import Enrollment, AddDropRequest


class EnrollmentSerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(
        source="student.get_full_name", read_only=True
    )
    avatar_url = serializers.SerializerMethodField()
    course_code = serializers.CharField(
        source="course_offering.course.code", read_only=True
    )
    course_title = serializers.CharField(
        source="course_offering.course.title", read_only=True
    )

    class Meta:
        model = Enrollment
        fields = [
            "id", "student", "student_name", "avatar_url", "course_offering",
            "course_code", "course_title", "status",
            "enrollment_source",
            "enrolled_at", "dropped_at", "completed_at", "updated_at",
        ]
        read_only_fields = [
            "id", "enrolled_at", "dropped_at", "completed_at", "updated_at",
        ]

    def get_avatar_url(self, obj) -> str:
        return avatar_url_for(obj.student)


class AddDropRequestSerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(
        source="student.get_full_name", read_only=True
    )
    avatar_url = serializers.SerializerMethodField()
    course_code = serializers.CharField(
        source="course_offering.course.code", read_only=True
    )

    class Meta:
        model = AddDropRequest
        fields = [
            "id", "student", "student_name", "avatar_url", "course_offering",
            "course_code", "request_type", "status",
            "reason", "reviewed_by", "review_notes",
            "reviewed_at", "created_at",
        ]
        read_only_fields = [
            "id", "reviewed_by", "review_notes", "reviewed_at", "created_at",
        ]

    def get_avatar_url(self, obj) -> str:
        return avatar_url_for(obj.student)
