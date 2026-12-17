"""
DRF serializers for Enrollment models (TG-2.3).
"""

from rest_framework import serializers

from academic.models import AddDropRequest, Enrollment
from accounts.api.serializers import avatar_url_for


class EnrollmentSerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(source="student.get_full_name", read_only=True)
    avatar_url = serializers.SerializerMethodField()
    course_code = serializers.CharField(source="course_offering.course.code", read_only=True)
    course_title = serializers.CharField(source="course_offering.course.title", read_only=True)
    #: The participant's course-level role in this offering's course.
    #: Resolved from TeachingAssignment when the participant is staff,
    #: falls back to "Student" for enrolled learners. Mirrors the same
    #: resolution the course view and roster use, so the UI's "what role
    #: is this person" cannot drift from the server's.
    role = serializers.SerializerMethodField()

    class Meta:
        model = Enrollment
        fields = [
            "id",
            "student",
            "student_name",
            "avatar_url",
            "course_offering",
            "course_code",
            "course_title",
            "status",
            "role",
            "enrollment_source",
            "enrolled_at",
            "dropped_at",
            "completed_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "enrolled_at",
            "dropped_at",
            "completed_at",
            "updated_at",
        ]

    def get_avatar_url(self, obj) -> str:
        return avatar_url_for(obj.student)

    def get_role(self, obj) -> str:
        """Resolve the participant's course role in this offering's course.

        Staff roles come from TeachingAssignment on one of the course's
        offerings; enrolled learners are "Student". A participant who is
        both (e.g. a senior student acting as TA) is shown with their staff
        role, because that is the role that governs what they may do in the
        course.
        """
        from academic.models.teaching import TeachingAssignment

        course_id = obj.course_offering.course_id
        assignment = (
            TeachingAssignment.objects.filter(
                user_id=obj.student_id,
                offering__course_id=course_id,
            )
            .select_related("offering")
            .first()
        )
        if assignment:
            return assignment.get_role_display()
        return "Student"


class AddDropRequestSerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(source="student.get_full_name", read_only=True)
    avatar_url = serializers.SerializerMethodField()
    course_code = serializers.CharField(source="course_offering.course.code", read_only=True)

    class Meta:
        model = AddDropRequest
        fields = [
            "id",
            "student",
            "student_name",
            "avatar_url",
            "course_offering",
            "course_code",
            "request_type",
            "status",
            "reason",
            "reviewed_by",
            "review_notes",
            "reviewed_at",
            "created_at",
        ]
        read_only_fields = [
            "id",
            "reviewed_by",
            "review_notes",
            "reviewed_at",
            "created_at",
        ]

    def get_avatar_url(self, obj) -> str:
        return avatar_url_for(obj.student)
