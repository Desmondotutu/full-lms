"""API views for Phase 2 quiz configuration models."""
from django.db.models import Q
from rest_framework import viewsets
from rest_framework.permissions import BasePermission, IsAuthenticated

from assessment.api.quiz_engine_serializers import (
    AssessmentAccessRuleSerializer,
    AssessmentAttemptSlotSerializer,
    AssessmentFeedbackBandSerializer,
    AssessmentOverrideSerializer,
    AssessmentSlotSerializer,
)
from assessment.models import (
    AssessmentAccessRule,
    AssessmentAttemptSlot,
    AssessmentFeedbackBand,
    AssessmentOverride,
    AssessmentSlot,
)
from core_platform.rbac import Permission, require_perm


class _StaffWrite(BasePermission):
    """Only staff roles may change quiz configuration rows."""

    def has_permission(self, request, view):
        return bool(
            request.user and request.user.is_authenticated
            and request.user.role in (
                "instructor", "institution_admin", "platform_admin",
            )
        )


def _write_permissions(view):
    if view.action in ("create", "update", "partial_update", "destroy"):
        return [IsAuthenticated(), _StaffWrite()]
    return [IsAuthenticated()]


class AssessmentSlotViewSet(viewsets.ModelViewSet):
    queryset = AssessmentSlot.objects.select_related(
        "question_version__question", "bank_entry", "set_reference",
    ).all()
    serializer_class = AssessmentSlotSerializer
    permission_classes = [IsAuthenticated]

    def get_permissions(self):
        return _write_permissions(self)

    def get_queryset(self):
        qs = super().get_queryset()
        assessment_id = self.request.query_params.get("assessment_id")
        if assessment_id:
            qs = qs.filter(assessment_id=assessment_id)
        return qs

    @require_perm(Permission.ASSESSMENT_CREATE)
    def create(self, request, *args, **kwargs):
        return super().create(request, *args, **kwargs)


class AssessmentFeedbackBandViewSet(viewsets.ModelViewSet):
    queryset = AssessmentFeedbackBand.objects.all()
    serializer_class = AssessmentFeedbackBandSerializer
    permission_classes = [IsAuthenticated]

    def get_permissions(self):
        return _write_permissions(self)

    def get_queryset(self):
        qs = super().get_queryset()
        assessment_id = self.request.query_params.get("assessment_id")
        if assessment_id:
            qs = qs.filter(assessment_id=assessment_id)
        return qs


class AssessmentOverrideViewSet(viewsets.ModelViewSet):
    queryset = AssessmentOverride.objects.select_related("user", "group").all()
    serializer_class = AssessmentOverrideSerializer
    permission_classes = [IsAuthenticated]

    def get_permissions(self):
        return _write_permissions(self)

    def get_queryset(self):
        qs = super().get_queryset()
        assessment_id = self.request.query_params.get("assessment_id")
        if assessment_id:
            qs = qs.filter(assessment_id=assessment_id)
        return qs

    def perform_create(self, serializer):
        serializer.save(created_by=self.request.user)


class AssessmentAccessRuleViewSet(viewsets.ModelViewSet):
    queryset = AssessmentAccessRule.objects.all()
    serializer_class = AssessmentAccessRuleSerializer
    permission_classes = [IsAuthenticated]

    def get_permissions(self):
        return _write_permissions(self)

    def get_queryset(self):
        qs = super().get_queryset()
        assessment_id = self.request.query_params.get("assessment_id")
        if assessment_id:
            qs = qs.filter(assessment_id=assessment_id)
        return qs


class AssessmentAttemptSlotViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = AssessmentAttemptSlot.objects.select_related(
        "question_version__question", "question_attempt",
    ).all()
    serializer_class = AssessmentAttemptSlotSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = super().get_queryset()
        attempt_id = self.request.query_params.get("attempt_id")
        if attempt_id:
            qs = qs.filter(attempt_id=attempt_id)
        if self.request.user.role == "student":
            from assessment.services.group_attempt_service import member_group_ids
            qs = qs.filter(attempt__is_preview=False).filter(
                Q(attempt__student=self.request.user)
                | Q(attempt__group_id__in=member_group_ids(self.request.user))
            )
        return qs
