"""
Calculation columns (row #67), course activity report (row #51), and
student preview (row #41) API.
"""
import logging

from django.core.exceptions import ValidationError
from rest_framework import serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from core_platform.audit import AuditLogger
from core_platform.rbac import Permission, require_perm
from academic.models import CalculationColumn, CourseOffering
from academic.services.gradebook_formula import safe_eval

logger = logging.getLogger(__name__)


class CalculationColumnSerializer(serializers.ModelSerializer):
    class Meta:
        model = CalculationColumn
        fields = [
            "id", "offering", "name", "formula", "is_published", "weight",
            "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def validate(self, attrs):
        # Partial updates keep the stored formula/offering when omitted.
        column = CalculationColumn(
            offering=attrs.get("offering") or (
                self.instance.offering if self.instance else None
            ),
            formula=attrs.get("formula") or (
                self.instance.formula if self.instance else ""
            ),
            weight=attrs.get("weight") or (
                self.instance.weight if self.instance else 0
            ),
        )
        try:
            column.clean()
        except ValidationError as exc:
            raise serializers.ValidationError(exc.messages)
        return attrs


def _is_staff(user, offering) -> bool:
    if not user or not user.is_authenticated:
        return False
    if user.role in ("institution_admin", "platform_admin"):
        return True
    if user.id == offering.instructor_id:
        return True
    from academic.models.teaching import TeachingAssignment
    return TeachingAssignment.objects.filter(
        offering=offering, user=user,
    ).exists()


class CalculationColumnViewSet(viewsets.ModelViewSet):
    """
    Formula-driven gradebook columns (row #67).

    GET  /api/calculation-columns/?offering=…
    POST /api/calculation-columns/            {offering, name, formula}
    GET  /api/calculation-columns/{id}/values/  → per-student computed values
    """

    serializer_class = CalculationColumnSerializer

    def get_queryset(self):
        user = self.request.user
        qs = CalculationColumn.objects.select_related("offering")
        offering_id = self.request.query_params.get("offering")
        if offering_id:
            qs = qs.filter(offering_id=offering_id)
        if user.role != "institution_admin":
            from django.db.models import Q

            from academic.models import Enrollment
            from academic.models.teaching import TeachingAssignment
            staff_ids = set(
                user.courses_taught.values_list("id", flat=True)
            ) | set(
                TeachingAssignment.objects.filter(user=user).values_list(
                    "offering_id", flat=True,
                )
            )
            # Students may list published columns of offerings they are
            # enrolled in; unpublished columns are staff-only (E12).
            enrolled_ids = set(
                Enrollment.objects.filter(
                    student=user, status="active",
                ).values_list("course_offering_id", flat=True)
            )
            qs = qs.filter(
                Q(offering_id__in=staff_ids)
                | Q(offering_id__in=enrolled_ids, is_published=True)
            )
        return qs

    @require_perm(Permission.GRADEBOOK_VIEW)
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @require_perm(Permission.GRADEBOOK_VIEW)
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)

    @require_perm(Permission.GRADEBOOK_EDIT)
    def create(self, request, *args, **kwargs):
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
        column = serializer.save(created_by=self.request.user)
        _audit(self.request.user, "gradecalc.created", column,
               {"formula": column.formula})

    @require_perm(Permission.GRADEBOOK_VIEW)
    @action(detail=True, methods=["get"])
    def values(self, request, pk=None):
        """Computed formula value per active student."""
        column = self.get_object()
        if not _is_staff(request.user, column.offering):
            return Response(
                {"detail": "Only course staff can view calculation values."},
                status=status.HTTP_403_FORBIDDEN,
            )
        rows = []
        for enrollment in column.offering.enrollments.filter(status="active"):
            try:
                value = column.compute_for_student(enrollment.student)
            except ValidationError:
                value = None
            rows.append({
                "enrollment_id": enrollment.id,
                "student_id": enrollment.student_id,
                "student_name": enrollment.student.get_full_name(),
                "value": value,
                "percentage": (
                    round(value * 100, 2) if value is not None else None
                ),
            })
        return Response({"column": column.name, "rows": rows})


class CourseActivityViewSet(viewsets.ViewSet):
    """
    Course Activity report (row #51): weekly per-student content
    progress + submission counts for one offering.
    """

    @require_perm(Permission.COURSE_VIEW)
    @action(detail=False, methods=["get"], url_path="course")
    def course(self, request):
        offering_id = request.query_params.get("offering_id")
        if not offering_id:
            return Response(
                {"detail": "offering_id is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        offering = CourseOffering.objects.filter(pk=offering_id).first()
        if offering is None:
            return Response({"detail": "Not found."}, status=404)
        if not _is_staff(request.user, offering):
            return Response(
                {"detail": "Only course staff can view the activity report."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return Response(_activity_report(offering))


def _activity_report(offering) -> dict:
    """
    The weekly buckets, from the service that owns their definition.

    Kept as a module-level name because the viewset above (and its tests) refer
    to it; the body moved to ``academic.services.activity_service`` so the
    course analytics tab reduces the *same* series instead of growing a second
    copy of the week policy.
    """
    from academic.services.activity_service import course_activity

    return course_activity(offering)


def _audit(actor, action, target, metadata):
    try:
        AuditLogger().log(
            actor=actor,
            action=action,
            target_type=target.__class__.__name__.lower(),
            target_id=target.id,
            metadata=metadata or {},
        )
    except Exception:
        logger.debug("audit failed for %s", action, exc_info=True)
