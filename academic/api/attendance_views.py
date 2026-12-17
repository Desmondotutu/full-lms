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
from rest_framework.views import APIView

from academic.models import AttendanceMeeting, CourseOffering, GradingScale
from academic.services import attendance_report_service, attendance_service
from accounts.api.serializers import avatar_url_for
from core_platform.audit import AuditLogger
from core_platform.rbac import Permission, require_perm

from .attendance_serializers import (
    AttendanceMarkSerializer,
    AttendanceMeetingSerializer,
    AttendancePolicySerializer,
    AttendanceRecordSerializer,
)

logger = logging.getLogger(__name__)


def _taught_offering_ids(user) -> set[int]:
    ids = set(user.courses_taught.values_list("id", flat=True))
    from academic.models.teaching import TeachingAssignment

    ids |= set(
        TeachingAssignment.objects.filter(user=user).values_list(
            "offering_id",
            flat=True,
        )
    )
    return ids


def _is_staff_for(user, offering) -> bool:
    if not user or not user.is_authenticated:
        return False
    if user.role == "institution_admin":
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
        if user.role != "institution_admin":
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
                {"detail": exc.messages},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(AttendanceRecordSerializer(saved, many=True).data)

    @require_perm(Permission.GRADEBOOK_VIEW)
    @action(detail=False, methods=["get"])
    def overall(self, request):
        """GET /api/attendance-meetings/overall/?offering=N — §5.2 view.

        The instructor's overall view: the roster × session matrix plus the
        stats bar, in one response (a grid that issued one request per
        session would be unusable on a full term). Staff-only, and
        deliberately *not* routed through the print/export views: reading a
        grid is not downloading a record, so it must not raise the FERPA
        bulk-export alerts those routes carry.
        """
        offering_id = request.query_params.get("offering")
        if not offering_id:
            return Response(
                {"detail": "'offering' is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        offering = get_object_or_404(CourseOffering, pk=offering_id)
        if not _is_staff_for(request.user, offering):
            return Response(
                {"detail": "Only course staff can view the attendance overview."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return Response(attendance_report_service.build_attendance_overview(offering))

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
        # One policy and one (band-prefetched) scale for the whole roster:
        # reading each student's figure against the chosen scale must not cost
        # two extra queries per student.
        policy = attendance_service.policy_for(meeting.offering)
        scale = attendance_service.scale_for(meeting.offering, policy=policy)
        rows = []
        for enrollment in (
            meeting.offering.enrollments.filter(status="active")
            .select_related("student")
            .order_by("student__last_name")
        ):
            summary = attendance_service.attendance_summary(
                enrollment,
                policy=policy,
                scale=scale,
            )
            rows.append(
                {
                    "enrollment_id": enrollment.id,
                    "student_id": enrollment.student_id,
                    "student_name": enrollment.student.get_full_name(),
                    "avatar_url": avatar_url_for(enrollment.student),
                    "status": marks.get(enrollment.id, ""),
                    "total_meetings": summary["total_meetings"],
                    "attendance_ratio": summary["attendance_ratio"],
                    # §5.3.4 — the same overall figure, read against the scale
                    # the instructor picked (percentage when none applies).
                    "attendance_grade": summary["attendance_grade"],
                }
            )
        return Response(
            {
                "meeting_id": meeting.id,
                "meeting_date": meeting.meeting_date,
                "locked": meeting.records_locked,
                "rows": rows,
            }
        )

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
        # No weight in the payload means "use the settings panel's weight" —
        # the panel owns that number now, so an unqualified resync must not
        # silently write a hard-coded 10% over it.
        raw_weight = request.data.get("weight")
        if raw_weight in (None, ""):
            weight = None
        else:
            try:
                weight = float(raw_weight)
            except (TypeError, ValueError):
                return Response(
                    {"detail": "weight must be numeric."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        component = attendance_service.sync_to_gradebook(
            offering,
            weight=weight,
            actor=request.user,
        )
        return Response(
            {
                "component_id": component.id,
                "component_name": component.name,
                "weight": str(component.weight),
            }
        )


def _attendance_settings_payload(offering, policy=None) -> dict:
    """The settings panel's whole state in one response.

    The panel needs the saved values *and* the pickable scales, so it makes
    one request rather than two. The scale list is whatever the institution
    actually has on file (never a hard-coded menu); ``effective_grading_scale_id``
    resolves unset to the course's own scale, and ``None`` means the default
    percentage reading.
    """
    policy = policy or attendance_service.policy_for(offering)
    scales = (
        GradingScale.objects.filter(institution_id=offering.course.institution_id)
        .prefetch_related("grade_points")
        .order_by("name")
    )
    return {
        "offering_id": offering.id,
        "settings": AttendancePolicySerializer(policy).data,
        "effective_grading_scale_id": (policy.grading_scale_id or offering.course.grading_scale_id),
        "course_grading_scale_id": offering.course.grading_scale_id,
        "grading_scales": [
            {
                "id": scale.id,
                "name": scale.name,
                "scale_type": scale.scale_type,
                "scale_type_display": scale.get_scale_type_display(),
                "is_default": scale.is_default,
                # The bands are the conversion the picker performs: the panel
                # shows what each choice does to a student's overall figure
                # instead of only storing an id (§5.3.4).
                "grade_points": [
                    {
                        "letter_grade": band.letter_grade,
                        "grade_point": str(band.grade_point),
                        "min_percentage": str(band.min_percentage),
                        "max_percentage": str(band.max_percentage),
                        "is_passing": band.is_passing,
                    }
                    for band in scale.grade_points.all()
                ],
            }
            for scale in scales
        ],
        "gradebook": _gradebook_state(offering),
    }


def _gradebook_state(offering) -> dict:
    """What the attendance column currently contributes, if anything."""
    from academic.models.gradebook import AssessmentComponent, ScoreEntry

    component = AssessmentComponent.objects.filter(
        course_offering=offering,
        name=attendance_service.ATTENDANCE_COMPONENT_NAME,
    ).first()
    if component is None:
        return {"exists": False, "component_id": None, "weight": None, "students_graded": 0}
    return {
        "exists": True,
        "component_id": component.id,
        "component_name": component.name,
        "weight": str(component.weight),
        "students_graded": ScoreEntry.objects.filter(component=component).count(),
    }


class AttendanceSettingsView(APIView):
    """Attendance settings panel — INSTRUCTOR-COURSE-VIEW-SPEC §5.3.

    GET   /api/courses/{offering_id}/attendance/settings/
    PATCH /api/courses/{offering_id}/attendance/settings/

    Reading is a gradebook read; writing is a gradebook edit *and* must be
    course staff, because the values it sets move every student's grade.
    Saving recalculates the gradebook column (and, when the switch is off,
    removes it) — the recalculation happens in the service, inside the same
    transaction as the settings write.
    """

    @require_perm(Permission.GRADEBOOK_VIEW)
    def get(self, request, offering_id, *args, **kwargs):
        offering = get_object_or_404(CourseOffering, pk=offering_id)
        if not _is_staff_for(request.user, offering):
            return Response(
                {"detail": "Only course staff can view attendance settings."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return Response(_attendance_settings_payload(offering))

    @require_perm(Permission.GRADEBOOK_EDIT)
    def patch(self, request, offering_id, *args, **kwargs):
        offering = get_object_or_404(CourseOffering, pk=offering_id)
        if not _is_staff_for(request.user, offering):
            return Response(
                {"detail": "Only course staff can change attendance settings."},
                status=status.HTTP_403_FORBIDDEN,
            )
        policy = attendance_service.policy_for(offering)
        serializer = AttendancePolicySerializer(
            policy,
            data=request.data,
            partial=True,
        )
        serializer.is_valid(raise_exception=True)
        try:
            policy, _component = attendance_service.save_attendance_policy(
                offering=offering,
                values=serializer.validated_data,
                actor=request.user,
            )
        except ValidationError as exc:
            return Response(
                {"detail": exc.messages},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(_attendance_settings_payload(offering, policy=policy))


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
