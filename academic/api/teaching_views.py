"""
Course-level teaching roles API (TG-6.3).

Endpoints:
- GET/POST /api/teaching-assignments/?offering=<id>     list / assign role
- GET/DELETE /api/teaching-assignments/<id>/            retrieve / remove

Only tenant admins and the offering's existing staff may manage roles.
Assignment changes are audit-logged.
"""

from django.shortcuts import get_object_or_404
from rest_framework import serializers, viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from academic.models import CourseOffering, TeachingAssignment
from core_platform.audit import AuditLogger, AuditEventAction
from core_platform.rbac import Permission, require_perm
from academic.services.chat_service import is_offering_staff


class TeachingAssignmentSerializer(serializers.ModelSerializer):
    user_name = serializers.CharField(source="user.get_full_name", read_only=True)
    user_email = serializers.CharField(source="user.email", read_only=True)
    avatar_url = serializers.SerializerMethodField()
    role_display = serializers.CharField(
        source="get_role_display", read_only=True
    )
    assigned_by_name = serializers.CharField(
        source="assigned_by.get_full_name", read_only=True, allow_null=True
    )
    offering_label = serializers.SerializerMethodField()

    class Meta:
        model = TeachingAssignment
        fields = [
            "id", "offering", "offering_label", "user", "user_name",
            "user_email", "avatar_url", "role", "role_display", "assigned_by",
            "assigned_by_name", "assigned_at",
        ]
        read_only_fields = ["id", "assigned_by", "assigned_at"]

    def get_offering_label(self, obj) -> str:
        return str(obj.offering)

    def get_avatar_url(self, obj) -> str:
        from accounts.api.serializers import avatar_url_for
        return avatar_url_for(obj.user)

    def validate(self, attrs):
        user = attrs.get("user")
        if user is not None:
            # A course role is granted *in a course*, so the holder's system
            # role must not be the gate: a Student is exactly the case the
            # two-layer model exists for (Part I §1.2 — "a Student
            # institution role is not the same as a Student course role"),
            # and refusing them here would make a student course-instructor
            # impossible to create through the API at all.
            from academic.services.course_access import assignable_teaching_roles
            from core_platform.rbac import effective_system_roles

            if not set(effective_system_roles(user)) & set(assignable_teaching_roles()):
                raise serializers.ValidationError(
                    f"A user whose system role is “{user.role}” cannot hold a "
                    f"teaching role."
                )
        offering = attrs.get("offering")
        if offering and user:
            if TeachingAssignment.objects.filter(
                offering=offering, user=user
            ).exists():
                raise serializers.ValidationError(
                    "This user already has a teaching role in this offering."
                )
            # Mirror TeachingAssignment.clean(): the primary instructor
            # implicitly holds the instructor role.
            if attrs.get("role") == "instructor" and offering.instructor_id == user.id:
                raise serializers.ValidationError(
                    "This user is already the primary instructor of the offering."
                )
            # One course role per course, enforced here because DRF never
            # calls Model.clean() — without this the rule would only apply
            # to forms, and the API would happily give a user "Grader" in
            # section 01 and "Course Builder" in section 02.
            role = attrs.get("role")
            if role:
                clash = (
                    TeachingAssignment.objects
                    .filter(user=user, offering__course=offering.course)
                    .exclude(role=role)
                    .select_related("offering")
                    .first()
                )
                if clash is not None:
                    raise serializers.ValidationError(
                        f"This user is already “{clash.get_role_display()}” in "
                        f"{offering.course.code} (section "
                        f"{clash.offering.section}). A user holds one course "
                        f"role per course — change it rather than adding a "
                        f"second."
                    )
        return attrs


class TeachingAssignmentViewSet(viewsets.ModelViewSet):
    """Assign and manage per-offering teaching roles."""

    serializer_class = TeachingAssignmentSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = TeachingAssignment.objects.select_related(
            "offering__course", "user", "assigned_by"
        )
        offering_id = self.request.query_params.get("offering")
        if offering_id:
            qs = qs.filter(offering_id=offering_id)
        user_id = self.request.query_params.get("user")
        if user_id:
            qs = qs.filter(user_id=user_id)
        return qs

    @require_perm(Permission.COURSE_VIEW)
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @require_perm(Permission.COURSE_VIEW)
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)

    @require_perm(Permission.COURSE_EDIT)
    def create(self, request, *args, **kwargs):
        return super().create(request, *args, **kwargs)

    @require_perm(Permission.COURSE_EDIT)
    def destroy(self, request, *args, **kwargs):
        return super().destroy(request, *args, **kwargs)

    def perform_create(self, serializer):
        offering = serializer.validated_data["offering"]
        user = self.request.user
        if user.role != "institution_admin" and not is_offering_staff(user, offering):
            self.permission_denied(
                self.request,
                message="Only teaching staff of this offering can assign roles.",
            )
        instance = serializer.save(assigned_by=user)
        _audit_assignment("granted", instance, user)

    def perform_destroy(self, instance):
        _audit_assignment("revoked", instance, self.request.user)
        instance.delete()


def _audit_assignment(action: str, instance: TeachingAssignment, actor) -> None:
    try:
        AuditLogger().log(
            actor=actor,
            action=f"teaching.role_{action}",
            target_type="teaching_assignment",
            target_id=instance.id,
            metadata={
                "offering_id": instance.offering_id,
                "user_id": instance.user_id,
                "role": instance.role,
            },
        )
    except Exception:
        pass
