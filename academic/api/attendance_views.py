"""
Attendance API — meetings, bulk marking, per-meeting grid, gradebook sync.

Blackboard parity Phase B (row #66):
- POST /api/attendance-meetings/{id}/mark/          → bulk upsert marks
- GET  /api/attendance-meetings/{id}/grid/          → roster + marks + ratios
- POST /api/attendance-meetings/{id}/lock|unlock/   → freeze a meeting
- POST /api/attendance-meetings/sync-gradebook/     → weighted column
"""
import logging

from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from accounts.api.serializers import avatar_url_for
from core_platform.audit import AuditLogger
from core_platform.rbac import Permission, require_perm
from academic.models import AttendanceMeeting, CourseOffering
from academic.services import attendance_service
from .attendance_serializers import (
    AttendanceMarkSerializer,
    AttendanceMeetingSerializer,
    AttendanceRecordSerializer,
)

logger = logging.getLogger(__name__)


def _taught_offering_ids(user) -> set[int]:
    ids = set(user.courses_taught.values_list("id", flat=True))
    from academic.models.teaching import TeachingAssignment
    ids |= set(
        TeachingAssignment.objects.filter(user=user).values_list(
            "offering_id", flat=True,
        )
    )
    return ids


def _is_staff_for(user, offering) -> bool:
    if not user or not user.is_authenticated:
        return False
    if user.role == "tenant_admin":
        return True
    return offering.id in _taught_offering_ids(user)


class AttendanceMeetingViewSet(viewsets.ModelViewSet):
    """CRUD + marking for class attendance meetings."""

    serializer_class = AttendanceMeetingSerializer

    def get_queryset(self):
        qs = AttendanceMeeting.objects.select_related("offering").order_by(
            "-meeting_date",
        )
        offering_id = self.request.query_params.get("offering")
        if offering_id:
            qs = qs.filter(offering_id=offering_id)
        user = self.request.user
        if user.role != "tenant_admin":
            qs = qs.filter(offering_id__in=_taught_offering_ids(user))
        return qs

    @require_perm(Permission.GRADEBOOK_VIEW)
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @require_perm(Permission.GRADEBOOK_VIEW)
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)

    @require_perm(Permission.GRADEBOOK_EDIT)
    def create(self, request, *args, **kwargs):
        offering_id = request.data.get("offering")
        if offering_id:
            offering = get_object_or_404(CourseOffering, pk=offering_id)
            if not _is_staff_for(request.user, offering):
                return Response(
                    {"detail": "Only course staff can manage attendance."},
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
        meeting = serializer.save(created_by=self.request.user)
        _audit(
            actor=self.request.user,
            action="attendance.meeting_created",
            target_type="attendance_meeting",
            target_id=meeting.id,
            metadata={"offering_id": meeting.offering_id},
        )

    # ── Marking ────────────────────────────────────────────────────────

    @require_perm(Permission.GRADEBOOK_EDIT)
    @action(detail=True, methods=["post"])
    def mark(self, request, pk=None):
        """Bulk upsert marks: {"records": [{enrollment_id, status}, …]}."""
        meeting = self.get_object()
        if not _is_staff_for(request.user, meeting.offering):
            return Response(
                {"detail": "Only course staff can take attendance."},
                status=status.HTTP_403_FORBIDDEN,
            )
        entries = request.data.get("records")
        if not isinstance(entries, list) or not entries:
            return Response(
                {"detail": "'records' must be a non-empty list."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        serializer = AttendanceMarkSerializer(data=entries, many=True)
        serializer.is_valid(raise_exception=True)
        try:
            saved = attendance_service.mark_attendance(
                meeting=meeting,
                entries=serializer.validated_data,
                actor=request.user,
            )
        except PermissionError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
        except ValidationError as exc:
            return Response(
                {"detail": exc.messages}, status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(AttendanceRecordSerializer(saved, many=True).data)

    @action(detail=True, methods=["get"])
    def grid(self, request, pk=None):
        """Roster rows for this meeting with current marks + ratios."""
        meeting = self.get_object()
        if not _is_staff_for(request.user, meeting.offering):
            return Response(
                {"detail": "Only course staff can view the attendance grid."},
                status=status.HTTP_403_FORBIDDEN,
            )
        marks = {r.enrollment_id: r.status for r in meeting.records.all()}
        rows = []
        for enrollment in (
            meeting.offering.enrollments.filter(status="active")
            .select_related("student")
            .order_by("student__last_name")
        ):
            summary = attendance_service.attendance_summary(enrollment)
            rows.append({
                "enrollment_id": enrollment.id,
                "student_id": enrollment.student_id,
                "student_name": enrollment.student.get_full_name(),
                "avatar_url": avatar_url_for(enrollment.student),
                "status": marks.get(enrollment.id, ""),
                "total_meetings": summary["total_meetings"],
                "attendance_ratio": summary["attendance_ratio"],
            })
        return Response({
            "meeting_id": meeting.id,
            "meeting_date": meeting.meeting_date,
            "locked": meeting.records_locked,
            "rows": rows,
        })

    @require_perm(Permission.GRADEBOOK_EDIT)
    @action(detail=True, methods=["post"])
    def lock(self, request, pk=None):
        meeting = self.get_object()
        if not _is_staff_for(request.user, meeting.offering):
            return Response(
                {"detail": "Only course staff can lock attendance."},
                status=status.HTTP_403_FORBIDDEN,
            )
        meeting.records_locked = True
        meeting.save(update_fields=["records_locked", "updated_at"])
        return Response({"id": meeting.id, "records_locked": True})

    @require_perm(Permission.GRADEBOOK_EDIT)
    @action(detail=True, methods=["post"])
    def unlock(self, request, pk=None):
        meeting = self.get_object()
        if not _is_staff_for(request.user, meeting.offering):
            return Response(
                {"detail": "Only course staff can unlock attendance."},
                status=status.HTTP_403_FORBIDDEN,
            )
        meeting.records_locked = False
        meeting.save(update_fields=["records_locked", "updated_at"])
        return Response({"id": meeting.id, "records_locked": False})

    @require_perm(Permission.GRADEBOOK_EDIT)
    @action(detail=False, methods=["post"])
    def sync_gradebook(self, request):
        """Push attendance into a weighted "Attendance" gradebook column."""
        offering_id = request.data.get("offering_id") or request.query_params.get(
            "offering_id",
        )
        if not offering_id:
            return Response(
                {"detail": "offering_id is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        offering = get_object_or_404(CourseOffering, pk=offering_id)
        if not _is_staff_for(request.user, offering):
            return Response(
                {"detail": "Only course staff can sync attendance."},
                status=status.HTTP_403_FORBIDDEN,
            )
        try:
            weight = float(request.data.get("weight", 10))
        except (TypeError, ValueError):
            return Response(
                {"detail": "weight must be numeric."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        component = attendance_service.sync_to_gradebook(
            offering, weight=weight, actor=request.user,
        )
        return Response({
            "component_id": component.id,
            "component_name": component.name,
            "weight": str(component.weight),
        })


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
