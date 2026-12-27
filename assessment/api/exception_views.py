"""
Assessment exception API — per-student overrides (Blackboard parity #61)
and bulk messaging of content non-starters (row #50).
"""
import logging

from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404
from rest_framework import serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from core_platform.rbac import Permission, require_perm
from academic.models import CourseOffering
from assessment.models import AssessmentException
from assessment.services import exception_service

logger = logging.getLogger(__name__)


class AssessmentExceptionSerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(
        source="student.get_full_name", read_only=True,
    )

    class Meta:
        model = AssessmentException
        fields = [
            "id", "assessment", "student", "student_name", "extra_attempts",
            "show_results_at", "hide_results_at", "reason", "granted_by",
            "created_at", "updated_at",
        ]
        read_only_fields = ["id", "granted_by", "created_at", "updated_at"]

    def validate(self, attrs):
        instance = AssessmentException(
            assessment=attrs.get("assessment") or (
                self.instance.assessment if self.instance else None
            ),
            student=attrs.get("student") or (
                self.instance.student if self.instance else None
            ),
            extra_attempts=attrs.get("extra_attempts", 0),
            show_results_at=attrs.get("show_results_at"),
            hide_results_at=attrs.get("hide_results_at"),
        )
        try:
            instance.clean()
        except ValidationError as exc:
            raise serializers.ValidationError(
                exc.message_dict if hasattr(exc, "message_dict") else exc.messages
            )
        return attrs


def _is_assessment_staff(user, assessment) -> bool:
    if not user or not user.is_authenticated:
        return False
    if user.role in ("institution_admin", "platform_admin"):
        return True
    offering = assessment.course_offering
    if user.id == offering.instructor_id:
        return True
    from academic.models.teaching import TeachingAssignment
    return TeachingAssignment.objects.filter(
        offering=offering, user=user,
    ).exists()


class AssessmentExceptionViewSet(viewsets.ModelViewSet):
    """
    CRUD for per-student assessment exceptions. Assessment staff only.

    Also exposes:
    - POST /api/assessment-exceptions/message-non-starters/
      {offering_id, subject, body} → notify enrolled students who have not
      started any course content (Blackboard "message non-starters", #50).
    """

    serializer_class = AssessmentExceptionSerializer

    def get_queryset(self):
        user = self.request.user
        qs = AssessmentException.objects.select_related(
            "assessment__course_offering", "student",
        ).order_by("assessment_id", "student__last_name")
        assessment_id = self.request.query_params.get("assessment")
        if assessment_id:
            qs = qs.filter(assessment_id=assessment_id)
        if user.role != "institution_admin":
            from academic.models.teaching import TeachingAssignment
            offering_ids = set(
                user.courses_taught.values_list("id", flat=True)
            ) | set(
                TeachingAssignment.objects.filter(user=user).values_list(
                    "offering_id", flat=True,
                )
            )
            qs = qs.filter(assessment__course_offering_id__in=offering_ids)
        return qs

    @require_perm(Permission.GRADEBOOK_VIEW)
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @require_perm(Permission.GRADEBOOK_VIEW)
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)

    @require_perm(Permission.GRADEBOOK_EDIT)
    def create(self, request, *args, **kwargs):
        assessment_id = request.data.get("assessment")
        if assessment_id:
            from assessment.models import Assessment
            assessment = get_object_or_404(Assessment, pk=assessment_id)
            if not _is_assessment_staff(request.user, assessment):
                return Response(
                    {"detail": "Only assessment staff can grant exceptions."},
                    status=status.HTTP_403_FORBIDDEN,
                )
        return super().create(request, *args, **kwargs)

    @require_perm(Permission.GRADEBOOK_EDIT)
    def update(self, request, *args, **kwargs):
        return super().update(request, *args, **kwargs)

    @require_perm(Permission.GRADEBOOK_EDIT)
    def partial_update(self, request, *args, **kwargs):
        return super().partial_update(request, *args, **kwargs)

    @require_perm(Permission.GRADEBOOK_EDIT)
    def destroy(self, request, *args, **kwargs):
        return super().destroy(request, *args, **kwargs)

    def perform_create(self, serializer):
        exception = serializer.save(granted_by=self.request.user)
        _audit(
            actor=self.request.user,
            action="assessment.exception_granted",
            target_type="assessment_exception",
            target_id=exception.id,
            metadata={
                "assessment_id": exception.assessment_id,
                "student_id": exception.student_id,
                "extra_attempts": exception.extra_attempts,
            },
        )

    @require_perm(Permission.GRADEBOOK_EDIT)
    @action(detail=False, methods=["post"], url_path="message-non-starters")
    def message_non_starters(self, request):
        """Notify every enrolled student who has not started any content."""
        offering_id = request.data.get("offering_id")
        if not offering_id:
            return Response(
                {"detail": "offering_id is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        offering = get_object_or_404(CourseOffering, pk=offering_id)
        user = request.user
        is_staff = (
            user.role in ("institution_admin", "platform_admin")
            or offering.instructor_id == user.id
            or (
                offering.id in
                _taught_offering_ids(user)
            )
        )
        if not is_staff:
            return Response(
                {"detail": "Only course staff can message non-starters."},
                status=status.HTTP_403_FORBIDDEN,
            )
        try:
            summary = exception_service.bulk_message_non_starters(
                offering=offering,
                actor=user,
                subject=request.data.get("subject", ""),
                body=request.data.get("body", ""),
            )
        except ValidationError as exc:
            return Response(
                {"detail": exc.message_dict
                 if hasattr(exc, "message_dict") else exc.messages},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(summary)


def _taught_offering_ids(user) -> set[int]:
    from academic.models.teaching import TeachingAssignment
    return set(
        TeachingAssignment.objects.filter(user=user).values_list(
            "offering_id", flat=True,
        )
    )


def _audit(*, actor, action, target_type, target_id, metadata=None):
    try:
        from core_platform.audit import AuditLogger
        AuditLogger().log(
            actor=actor,
            action=action,
            target_type=target_type,
            target_id=target_id,
            metadata=metadata or {},
        )
    except Exception:
        logger.debug("audit failed for %s", action, exc_info=True)
