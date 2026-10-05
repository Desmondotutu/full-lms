"""
Content delivery API — learner progress tracking, instructor progress
reports, and conditional availability rule management.

Blackboard parity (docs/compare/blackboard-gap-analysis.md):
- rows #48/#49: progress tracking + student progress matrix
- row #21: conditional availability rules (date/performance/sequence/user/group)
"""
import logging

from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response

from core_platform.audit import AuditEventAction, AuditLogger
from core_platform.ferpa_guard import guard_record_bulk_access
from core_platform.rbac import Permission, require_perm
from academic.models import (
    Enrollment,
    ContentAvailabilityRule,
    ContentItem,
    ContentProgress,
    CourseOffering,
)
from academic.services import content_delivery_service as cds
from .content_delivery_serializers import AvailabilityRuleSerializer

logger = logging.getLogger(__name__)


def _is_offering_staff(user, offering) -> bool:
    """Primary instructor, TeachingAssignment staff, or tenant admin."""
    if not user or not user.is_authenticated:
        return False
    if user.role == "tenant_admin":
        return True
    return cds.is_course_staff(user, offering.course)


class ContentProgressViewSet(viewsets.ViewSet):
    """
    Learner progress endpoints.

    POST /api/content-progress/{item_id}/mark-started/
    POST /api/content-progress/{item_id}/mark-completed/
    GET  /api/content-progress/course/{course_id}/   (own progress summary)
    """

    @action(detail=True, methods=["post"], url_path="mark-started")
    def mark_started(self, request, pk=None):
        item = get_object_or_404(ContentItem, pk=pk)
        try:
            progress = cds.mark_started(item=item, user=request.user)
        except ValidationError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self._serialize(progress))

    @action(detail=True, methods=["post"], url_path="mark-completed")
    def mark_completed(self, request, pk=None):
        item = get_object_or_404(ContentItem, pk=pk)
        try:
            progress = cds.mark_completed(item=item, user=request.user)
        except ValidationError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        _audit(
            actor=request.user,
            action="content.item_completed",
            target_type="content_item",
            target_id=item.id,
            metadata={"enrollment_id": progress.enrollment_id},
        )
        return Response(self._serialize(progress))

    @action(detail=False, methods=["get"], url_path=r"course/(?P<course_id>\d+)")
    def course_summary(self, request, course_id=None):
        """The requesting student's per-item progress in one course."""
        from academic.models.course import Course
        course = get_object_or_404(Course, pk=course_id)
        enrollment = cds._active_enrollment(request.user, course)
        if enrollment is None:
            return Response(
                {"detail": "You are not actively enrolled in this course."},
                status=status.HTTP_403_FORBIDDEN,
            )
        records = ContentProgress.objects.filter(
            enrollment=enrollment,
        ).values("content_item_id", "started_at", "completed_at")
        items = []
        for r in records:
            if r["completed_at"]:
                st = "completed"
            elif r["started_at"]:
                st = "started"
            else:
                st = "not_started"
            items.append({
                "content_item_id": r["content_item_id"],
                "status": st,
                "started_at": r["started_at"],
                "completed_at": r["completed_at"],
            })
        return Response({
            "enrollment_id": enrollment.id,
            "course_id": course.id,
            "items": items,
        })

    @staticmethod
    def _serialize(progress: ContentProgress) -> dict:
        return {
            "id": progress.id,
            "content_item": progress.content_item_id,
            "enrollment": progress.enrollment_id,
            "status": progress.status,
            "started_at": progress.started_at,
            "completed_at": progress.completed_at,
        }


class ProgressReportViewSet(viewsets.ViewSet):
    """
    Instructor-facing progress analytics.

    GET /api/progress-reports/offering/?offering_id=<id>
        Student × content-item progress matrix for one offering.
    """

    @require_perm(Permission.COURSE_VIEW)
    @action(detail=False, methods=["get"])
    def offering(self, request):
        offering_id = request.query_params.get("offering_id")
        if not offering_id:
            return Response(
                {"detail": "offering_id query parameter is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        offering = get_object_or_404(CourseOffering, pk=offering_id)
        if not _is_offering_staff(request.user, offering):
            return Response(
                {"detail": "Only course staff can view the progress report."},
                status=status.HTTP_403_FORBIDDEN,
            )
        # The matrix spans every enrolled student — a
        # bulk read under the FERPA guard's actor budget.
        frequency = guard_record_bulk_access(request.user, request)
        matrix = cds.progress_matrix(offering)
        _audit(
            actor=request.user,
            action=AuditEventAction.USER_RECORD_ACCESSED,
            target_type="user",
            target_id=request.user.id,
            metadata={
                "record_type": "progress_report",
                "scope": "offering",
                "offering_id": offering.id,
                "access_frequency": frequency,
            },
        )
        return Response(matrix)

    @require_perm(Permission.COURSE_VIEW)
    @action(detail=False, methods=["get"], url_path="student-preview")
    def student_preview(self, request):
        """
        GET /api/progress-reports/student-preview/?course_id=<id>

        Student Preview (Blackboard row #41): staff see the course exactly
        as an enrolled student would — availability rules, lock reasons,
        published/unpublished states — without affecting real progress.
        """
        from academic.models.course import Course

        course_id = request.query_params.get("course_id")
        if not course_id:
            return Response(
                {"detail": "course_id query parameter is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        course = get_object_or_404(Course, pk=course_id)
        if not cds.is_course_staff(request.user, course):
            return Response(
                {"detail": "Only course staff can use student preview."},
                status=status.HTTP_403_FORBIDDEN,
            )
        # Learner-eyes view: evaluate with user=None and enrollment=None so
        # no staff bypass and no progress applies — a fresh student's view.
        learner_view = _learner_view_for_preview(course)
        return Response({
            "course_id": course.id,
            "preview": True,
            "modules": learner_view,
        })

    # ── Session-backed student preview (enter / exit / state) ─────────

    @require_perm(Permission.COURSE_VIEW)
    @action(detail=False, methods=["post"], url_path="student-preview/enter")
    def student_preview_enter(self, request):
        """
        POST /api/progress-reports/student-preview/enter/ {course_id}

        Turns on per-session student-preview mode for one course the staff
        member teaches. While active, /api/student/my-courses/ additionally
        returns the course rendered with learner eyes (no staff bypass,
        no progress), exactly as a fresh student would see it.
        """
        from academic.models.course import Course

        course_id = request.data.get("course_id")
        if not course_id:
            return Response(
                {"detail": "course_id is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        course = get_object_or_404(Course, pk=course_id)
        if not cds.is_course_staff(request.user, course):
            return Response(
                {"detail": "Only course staff can use student preview."},
                status=status.HTTP_403_FORBIDDEN,
            )
        request.session["student_preview_course_id"] = course.id
        _audit(
            actor=request.user,
            action="course.student_preview_started",
            target_type="course",
            target_id=course.id,
        )
        return Response({
            "active": True,
            "course_id": course.id,
            "course_code": course.code,
            "course_title": course.title,
        })

    @require_perm(Permission.COURSE_VIEW)
    @action(detail=False, methods=["post"], url_path="student-preview/exit")
    def student_preview_exit(self, request):
        """POST /api/progress-reports/student-preview/exit/ — leave preview mode."""
        ended_id = request.session.pop("student_preview_course_id", None)
        if ended_id:
            _audit(
                actor=request.user,
                action="course.student_preview_ended",
                target_type="course",
                target_id=ended_id,
            )
        return Response({"active": False})

    @action(detail=False, methods=["get"], url_path="student-preview/state")
    def student_preview_state(self, request):
        """GET /api/progress-reports/student-preview/state/ — banner polling."""
        course_id = request.session.get("student_preview_course_id")
        if not course_id:
            return Response({"active": False})
        from academic.models.course import Course

        course = Course.objects.filter(pk=course_id).first()
        if course is None or not cds.is_course_staff(request.user, course):
            # Stale or unauthorized state — clear it defensively.
            request.session.pop("student_preview_course_id", None)
            return Response({"active": False})
        return Response({
            "active": True,
            "course_id": course.id,
            "course_code": course.code,
            "course_title": course.title,
        })


def _learner_view_for_preview(course) -> list:
    """What a hypothetical enrolled student with no progress would see."""
    from academic.services.content_delivery_service import (
        item_state,
        module_state,
    )
    from academic.models.course import CourseModule

    out = []
    for mod in CourseModule.objects.filter(course=course).order_by("order"):
        m_state = module_state(mod, None, None)
        if not m_state.available:
            continue
        items_out = []
        for item in mod.content_items.order_by("order"):
            i_state = item_state(item, None, None)
            items_out.append({
                "id": item.id,
                "title": item.title,
                "content_type": item.content_type,
                "order": item.order,
                "is_formative": item.is_formative,
                "locked": not i_state.available,
                "lock_reason": "; ".join(i_state.reasons) if not i_state.available else "",
                "progress_status": "not_started",
            })
        out.append({
            "id": mod.id,
            "title": mod.title,
            "order": mod.order,
            "description": mod.description or "",
            "content_items": items_out,
        })
    return out


class AvailabilityRuleViewSet(viewsets.ModelViewSet):
    """
    CRUD for conditional availability rules on content items.

    Instructors manage rules for courses they teach; tenant admins for all.
    """
    serializer_class = AvailabilityRuleSerializer

    def get_queryset(self):
        qs = ContentAvailabilityRule.objects.select_related(
            "content_item__module__course",
        ).order_by("content_item_id", "id")
        user = self.request.user
        item_id = self.request.query_params.get("content_item")
        if item_id:
            qs = qs.filter(content_item_id=item_id)
        if user.role != "tenant_admin":
            from academic.models.teaching import TeachingAssignment
            taught_courses = set(
                user.courses_taught.values_list("course_id", flat=True)
            ) | set(
                TeachingAssignment.objects.filter(user=user).values_list(
                    "offering__course_id", flat=True,
                )
            )
            qs = qs.filter(content_item__module__course_id__in=taught_courses)
        return qs.distinct()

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
    def update(self, request, *args, **kwargs):
        return super().update(request, *args, **kwargs)

    @require_perm(Permission.COURSE_EDIT)
    def partial_update(self, request, *args, **kwargs):
        return super().partial_update(request, *args, **kwargs)

    @require_perm(Permission.COURSE_EDIT)
    def destroy(self, request, *args, **kwargs):
        return super().destroy(request, *args, **kwargs)

    def perform_create(self, serializer):
        rule = serializer.save(created_by=self.request.user)
        _audit(
            actor=self.request.user,
            action="content.availability_rule_created",
            target_type="content_availability_rule",
            target_id=rule.id,
            metadata={
                "content_item_id": rule.content_item_id,
                "rule_type": rule.rule_type,
            },
        )

    def perform_destroy(self, instance):
        _audit(
            actor=self.request.user,
            action="content.availability_rule_deleted",
            target_type="content_availability_rule",
            target_id=instance.id,
            metadata={"content_item_id": instance.content_item_id},
        )
        instance.delete()


def _audit(*, actor, action, target_type, target_id, metadata=None):
    try:
        AuditLogger().log(
            actor=actor,
            action=action,
            target_type=target_type,
            target_id=target_id,
            metadata=metadata or {},
        )
    except Exception:
        logger.debug("audit log failed for %s", action, exc_info=True)
