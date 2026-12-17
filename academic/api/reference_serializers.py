"""
DRF serializers for reference/institutional data models (TG-2.1).
"""

from rest_framework import serializers

from academic.models import (
    AcademicSession,
    Department,
    Institution,
    Program,
    Term,
)


class InstitutionSerializer(serializers.ModelSerializer):
    class Meta:
        model = Institution
        fields = [
            "id",
            "name",
            "short_name",
            "description",
            "email",
            "phone",
            "website",
            "address",
            "primary_color",
            "max_credit_hours_per_term",
            "min_credit_hours_full_time",
            "is_active",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]


class DepartmentSerializer(serializers.ModelSerializer):
    institution_name = serializers.CharField(source="institution.name", read_only=True)
    head_name = serializers.CharField(source="head.get_full_name", read_only=True)

    class Meta:
        model = Department
        fields = [
            "id",
            "institution",
            "institution_name",
            "name",
            "code",
            "description",
            "head",
            "head_name",
            "is_active",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]


class ProgramSerializer(serializers.ModelSerializer):
    # Explicit FK field so the admin-panel FKSelect (which sends integer IDs)
    # is accepted by DRF's serializer without ambiguity.  allow_null covers
    # the optional-department case; the model enforces institution required.
    institution = serializers.PrimaryKeyRelatedField(
        queryset=Institution.objects.all(),
        allow_null=False,
        required=True,
    )

    # Explicit choice field so the admin-panel <select> sends plain strings
    # (e.g. "elective") that are validated against the model choices.
    program_type = serializers.ChoiceField(
        choices=Program.PROGRAM_TYPE_CHOICES,
        required=True,
    )

    institution_name = serializers.CharField(source="institution.name", read_only=True)
    department_name = serializers.CharField(source="department.name", read_only=True)
    required_course_ids = serializers.PrimaryKeyRelatedField(
        source="required_courses",
        many=True,
        read_only=True,
    )
    elective_course_ids = serializers.PrimaryKeyRelatedField(
        source="elective_courses",
        many=True,
        read_only=True,
    )

    class Meta:
        model = Program
        fields = [
            "id",
            "institution",
            "institution_name",
            "department",
            "department_name",
            "name",
            "code",
            "program_type",
            "description",
            "total_credits_required",
            "core_credits_required",
            "elective_credits_required",
            "required_course_ids",
            "elective_course_ids",
            "min_terms",
            "max_terms",
            "is_active",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]


class AcademicSessionSerializer(serializers.ModelSerializer):
    institution_name = serializers.CharField(source="institution.name", read_only=True)
    term_count = serializers.IntegerField(source="terms.count", read_only=True)

    class Meta:
        model = AcademicSession
        fields = [
            "id",
            "institution",
            "institution_name",
            "name",
            "code",
            "start_date",
            "end_date",
            "is_current",
            "is_active",
            "term_count",
            "created_at",
        ]
        read_only_fields = ["id", "created_at"]


class TermSerializer(serializers.ModelSerializer):
    session_name = serializers.CharField(source="session.name", read_only=True)
    is_registration_open = serializers.BooleanField(read_only=True)
    can_add_courses = serializers.BooleanField(read_only=True)
    can_drop_courses = serializers.BooleanField(read_only=True)

    class Meta:
        model = Term
        fields = [
            "id",
            "session",
            "session_name",
            "name",
            "code",
            "term_type",
            "start_date",
            "end_date",
            "registration_open",
            "registration_close",
            "add_deadline",
            "drop_deadline",
            "grade_submission_deadline",
            "is_registration_open",
            "can_add_courses",
            "can_drop_courses",
            "is_active",
            "created_at",
        ]
        read_only_fields = ["id", "created_at"]
