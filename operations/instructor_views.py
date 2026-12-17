"""
Instructor availability & assignment API (Phase 3, Sprint 14 — §3.6).

Endpoints (tenant-scoped, mounted under /api/operations/):

  GET/POST        /api/operations/instructor-availability/
  GET/PATCH       /api/operations/instructor-availability/{id}/
  GET/POST        /api/operations/instructor-absences/
  POST            /api/operations/instructor-absences/{id}/approve/
  GET             /api/operations/instructor-board/          live status
  GET             /api/operations/instructors/{id}/workload/
  GET             /api/operations/instructors/{id}/commitments/
  POST            /api/operations/classroom-bookings/{id}/assign/
  DELETE          /api/operations/classroom-assignments/{id}/
  GET             /api/operations/unified-calendar/?days=
  GET             /api/operations/coverage-gaps/?from=&to=

Authority model: an instructor may declare **their own** availability and
book out their own time. A coordinator may do both for anyone — and the
on-behalf write is audited, because quietly widening someone's declared
availability is how a duty breach happens. Reading the board needs
``schedule.manage`` or being the instructor the row belongs to.

Refusals are **409** carrying the clashing commitments, the covering absence,
the duty warnings and the instructors who *are* free — "you cannot assign
Bob" is not something a coordinator can act on.
"""

from __future__ import annotations

import datetime

from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models import CustomUser
from core_platform.rbac import Permission, has_permission
from operations.classroom_models import ClassroomBooking
from operations.instructor_models import (
    ClassroomInstructorAssignment,
    InstructorAbsence,
    InstructorAvailabilityWindow,
)
from operations.instructor_serializers import (
    AssignmentRequestSerializer,
    ClassroomAssignmentSerializer,
    InstructorAbsenceSerializer,
    InstructorAvailabilityWindowSerializer,
)
from operations.services.classrooms import campus_timezone
from operations.services.instructors import (
    AssignmentRefusal,
    assign_instructor,
    board,
    commitments,
    coverage_gaps,
    duty_warnings_for,
    unified_calendar,
    workload,
)


def _audit(action_name: str, target_type: str, target_id, actor, **metadata) -> None:
    try:
        from core_platform.audit import AuditLogger

        AuditLogger().log(
            actor=actor,
            action=action_name,
            target_type=target_type,
            target_id=target_id,
            metadata=metadata,
        )
    except Exception:
        pass


def _may_manage_schedule(user) -> bool:
    return has_permission(user, Permission.SCHEDULE_MANAGE)


class AvailabilityManager(BasePermission):
    """
    Writes need either schedule.manage **or** ownership of the record.

    Declaring your own hours is the normal case and needs no special
    permission; only editing *someone else's* does. Checking that here as
    well as in the view keeps a 403 at the gate rather than after
    validation, and the view re-checks so the rule survives a second entry
    point.
    """

    message = (
        "You may only declare your own availability, or manage an "
        "instructor's hours if you are a coordinator."
    )

    def has_permission(self, request, view) -> bool:
        if request.method in ("GET", "HEAD", "OPTIONS"):
            return True
        if _may_manage_schedule(request.user):
            return True
        target = self._target_instructor(request, view)
        # No instructor named ⇒ a self-declaration, which is always allowed.
        return target is None or target == request.user.pk

    @staticmethod
    def _target_instructor(request, view) -> int | None:
        """
        The instructor this write is about, or ``None`` for a self-write.

        ``None`` means "nobody was named", which is the normal case for an
        instructor declaring their own hours — the view then fills in the
        request user. Only an *explicitly named* other person turns a write
        into an on-behalf edit that needs schedule.manage.
        """
        if isinstance(getattr(request, "data", None), dict):
            for key in ("instructor", "instructor_id"):
                value = request.data.get(key)
                if value not in (None, ""):
                    try:
                        return int(value)
                    except (TypeError, ValueError):
                        return None
            return None
        pk = getattr(view, "kwargs", {}).get("pk")
        try:
            return int(pk) if pk else None
        except (TypeError, ValueError):
            return None


class InstructorAvailabilityViewSet(viewsets.ModelViewSet):
    """
    Declared availability.

    An instructor writing their own window is the normal case; a coordinator
    writing someone else's sets ``declared_on_behalf`` so the roster can show
    who changed whose hours.
    """

    queryset = InstructorAvailabilityWindow.objects.select_related(
        "instructor",
        "declared_by",
    ).all()
    serializer_class = InstructorAvailabilityWindowSerializer
    permission_classes = [IsAuthenticated, AvailabilityManager]

    def get_queryset(self):
        qs = super().get_queryset()
        params = self.request.query_params
        if instructor_id := params.get("instructor"):
            qs = qs.filter(instructor_id=instructor_id)
        if params.get("active") in ("1", "true", "True"):
            qs = qs.filter(is_active=True)
        if (weekday := params.get("weekday")) not in (None, ""):
            qs = qs.filter(weekday=int(weekday))
        return qs

    def perform_create(self, serializer):
        user = self.request.user
        on_behalf = False
        instructor = serializer.validated_data.get("instructor")

        # Declaring your own hours needs no special permission; declaring
        # someone else's does, and is recorded as such.
        if instructor is None or instructor.pk == user.pk:
            instructor = user
        elif _may_manage_schedule(user):
            on_behalf = True
        else:
            from rest_framework.exceptions import PermissionDenied

            raise PermissionDenied("You may only declare your own availability.")

        window = serializer.save(
            instructor=instructor,
            declared_by=user,
            declared_on_behalf=on_behalf,
        )
        _audit(
            "operations.availability_declared",
            "instructor_availability",
            window.pk,
            user,
            instructor=instructor.pk,
            on_behalf=on_behalf,
            weekday=window.weekday,
        )

    def perform_update(self, serializer):
        window = serializer.save()
        _audit(
            "operations.availability_updated",
            "instructor_availability",
            window.pk,
            self.request.user,
            instructor=window.instructor_id,
        )


class InstructorAbsenceViewSet(viewsets.ModelViewSet):
    """Leave, sickness, training and personal absence."""

    queryset = InstructorAbsence.objects.select_related(
        "instructor",
        "substitute",
        "approved_by",
    ).all()
    serializer_class = InstructorAbsenceSerializer
    permission_classes = [IsAuthenticated, AvailabilityManager]

    def get_queryset(self):
        qs = super().get_queryset()
        params = self.request.query_params
        if instructor_id := params.get("instructor"):
            qs = qs.filter(instructor_id=instructor_id)
        if status_filter := params.get("status"):
            qs = qs.filter(status=status_filter)
        return qs

    def perform_create(self, serializer):
        user = self.request.user
        instructor = serializer.validated_data.get("instructor")
        if instructor is None or instructor.pk == user.pk:
            instructor = user
        elif not _may_manage_schedule(user):
            from rest_framework.exceptions import PermissionDenied

            raise PermissionDenied("You may only record your own absence.")

        absence = serializer.save(instructor=instructor, created_by=user)
        # An instructor booking themselves out approves it; a coordinator
        # records it as pending so the CFI can see it.
        if _may_manage_schedule(user) and absence.status == "approved":
            absence.approved_by = user
            absence.save(update_fields=["approved_by"])
        _audit(
            "operations.absence_recorded",
            "instructor_absence",
            absence.pk,
            user,
            instructor=absence.instructor_id,
            category=absence.category,
        )
        _notify_absence(absence, user)

    def perform_update(self, serializer):
        absence = serializer.save()
        _audit(
            "operations.absence_updated",
            "instructor_absence",
            absence.pk,
            self.request.user,
            status=absence.status,
        )

    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        """POST /instructor-absences/{id}/approve/ — the coordinator's sign-off."""
        if not _may_manage_schedule(request.user):
            return Response(
                {"detail": "Only a coordinator may approve an absence."},
                status=status.HTTP_403_FORBIDDEN,
            )
        absence = self.get_object()
        if absence.status == "approved":
            return Response(
                {"code": "already_approved", "detail": "That absence is already approved."},
                status=status.HTTP_409_CONFLICT,
            )
        absence.status = "approved"
        absence.approved_by = request.user
        absence.save(update_fields=["status", "approved_by", "updated_at"])
        _audit(
            "operations.absence_approved",
            "instructor_absence",
            absence.pk,
            request.user,
            instructor=absence.instructor_id,
        )
        _notify_absence(absence, request.user)
        return Response(InstructorAbsenceSerializer(absence).data)


def _notify_absence(absence: InstructorAbsence, actor) -> None:
    """Tell the instructor their time off is recorded or approved."""
    try:
        from core_platform.notifications import (
            NotificationChannel,
            NotificationService,
        )

        NotificationService().send(
            template_key="instructor_absence_recorded",
            recipient=absence.instructor,
            channels=[NotificationChannel.IN_APP],
            variables={
                "category": absence.get_category_display(),
                "when": absence.start_at.strftime("%Y-%m-%d %H:%M"),
                "until": absence.end_at.strftime("%Y-%m-%d %H:%M"),
                "status": absence.get_status_display(),
                "actor": actor.get_full_name() or actor.email,
            },
        )
    except Exception:
        pass


class InstructorBoardView(APIView):
    """
    GET /api/operations/instructor-board/

    The live board. Needs ``schedule.manage``, or being an instructor (who
    then sees only their own row) — a student has no business reading a
    staff availability board.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        if _may_manage_schedule(request.user):
            return Response(board())

        if request.user.role in ("instructor", "chief_flight_instructor"):
            from operations.services.instructors import live_status

            return Response(
                {
                    "at": timezone.now().isoformat(),
                    "timezone": campus_timezone(),
                    "rows": [live_status(request.user)],
                    "counts": {},
                    "total": 1,
                    "scope": "self",
                }
            )
        from rest_framework.exceptions import PermissionDenied

        raise PermissionDenied("Only coordinators may read the instructor board.")


class InstructorWorkloadView(APIView):
    """
    GET /api/operations/instructors/{id}/workload/?week_of=YYYY-MM-DD

    Teaching load, flight hours and the duty standing, with both the
    individual's own view and the coordinator's.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request, instructor_id):
        instructor = get_object_or_404(CustomUser, pk=instructor_id)
        if instructor.pk != request.user.pk and not _may_manage_schedule(request.user):
            from rest_framework.exceptions import PermissionDenied

            raise PermissionDenied("You may only read your own workload.")
        raw = request.query_params.get("week_of")
        week_of = datetime.date.fromisoformat(raw) if raw else None
        return Response(workload(instructor, week_of=week_of))


class InstructorCommitmentsView(APIView):
    """
    GET /api/operations/instructors/{id}/commitments/?from=&to=

    What the instructor is holding, from **both** Sprint 10 and Sprint 13 —
    the view that proves an assignment is (or is not) a clash.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request, instructor_id):
        instructor = get_object_or_404(CustomUser, pk=instructor_id)
        if instructor.pk != request.user.pk and not _may_manage_schedule(request.user):
            from rest_framework.exceptions import PermissionDenied

            raise PermissionDenied("You may only read your own commitments.")

        now = timezone.now()
        start = _parse(request.query_params.get("from"), now)
        end = _parse(request.query_params.get("to"), now + datetime.timedelta(days=7))
        rows = [c.as_dict() for c in commitments(instructor, start, end)]
        return Response(
            {
                "user_id": instructor.pk,
                "from": start.isoformat(),
                "to": end.isoformat(),
                "timezone": campus_timezone(),
                "commitments": rows,
                "count": len(rows),
                "duty_warnings": duty_warnings_for(instructor, start, end),
            }
        )


def _parse(raw, fallback):
    """
    Parse an ISO 8601 instant from the query string, else the fallback.

    The retry exists because a query string decodes ``+`` as a space, so
    ``?from=2026-10-12T00:00:00+00:00`` arrives as ``...T00:00:00 00:00`` and
    fails to parse. Silently falling back here meant the coverage-gaps and
    availability endpoints answered a *different range* than the one asked
    for — found because the gaps test happened to run on a Monday, the one
    day the fallback range contains an unstaffed Monday. The same defect was
    fixed in the simulator board's ``?at=``; the audit export's ``since``/
    ``until`` fail loudly (400) on the same input, which is acceptable.
    """
    if not raw:
        return fallback
    from django.utils.dateparse import parse_datetime

    candidates = [raw]
    if " " in raw:
        head, _, tail = raw.rpartition(" ")
        candidates.append(f"{head}+{tail}")
    for candidate in candidates:
        try:
            parsed = parse_datetime(candidate)
        except (TypeError, ValueError):
            continue
        if parsed is not None:
            if timezone.is_naive(parsed):
                return timezone.make_aware(parsed)
            return parsed
    return fallback


class ClassroomAssignmentView(APIView):
    """
    POST /api/operations/classroom-bookings/{id}/assign/ — staff a session.

    A clash, a covering absence, a hard duty block, or (when the caller asks)
    working outside a declared window, is a **409** whose body names the
    problem and lists instructors who are actually free.
    """

    permission_classes = [IsAuthenticated, AvailabilityManager]

    def post(self, request, booking_id):
        booking = get_object_or_404(ClassroomBooking, pk=booking_id)
        payload = AssignmentRequestSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        data = payload.validated_data

        instructor = get_object_or_404(CustomUser, pk=data["instructor"])
        try:
            assignment = assign_instructor(
                booking=booking,
                instructor=instructor,
                actor=request.user,
                role=data["role"],
                enforce_declaration=data["enforce_declaration"],
            )
        except AssignmentRefusal as exc:
            return Response(exc.as_dict(), status=status.HTTP_409_CONFLICT)

        return Response(
            ClassroomAssignmentSerializer(assignment).data,
            status=status.HTTP_201_CREATED,
        )


class ClassroomAssignmentDetailView(APIView):
    """DELETE /api/operations/classroom-assignments/{id}/ — unstaff a session."""

    permission_classes = [IsAuthenticated, AvailabilityManager]

    def delete(self, request, assignment_id):
        assignment = get_object_or_404(
            ClassroomInstructorAssignment,
            pk=assignment_id,
        )
        _audit(
            "operations.instructor_unassigned",
            "classroom_assignment",
            assignment.pk,
            request.user,
            instructor=assignment.instructor_id,
            booking=assignment.booking_id,
        )
        assignment.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class UnifiedCalendarView(APIView):
    """
    GET /api/operations/unified-calendar/?days=30

    Sprint 14 task 5 — one calendar from rooms, aircraft and simulator time,
    so planning a week does not mean opening three screens.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        try:
            days = int(request.query_params.get("days", 30))
        except (TypeError, ValueError):
            days = 30
        days = max(1, min(days, 365))
        feed = unified_calendar(days)
        by_resource: dict[str, int] = {}
        for entry in feed:
            by_resource[entry["resource"]] = by_resource.get(entry["resource"], 0) + 1
        return Response(
            {
                "days": days,
                "timezone": campus_timezone(),
                "entries": feed,
                "count": len(feed),
                "by_resource": by_resource,
            }
        )


class CoverageGapView(APIView):
    """
    GET /api/operations/coverage-gaps/?from=&to=

    Declared-but-unstaffed hours in a range — the inverse of "is Bob free":
    which advertised windows have nobody assigned.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        now = timezone.now()
        start = _parse(
            request.query_params.get("from"),
            now.replace(hour=0, minute=0, second=0, microsecond=0),
        )
        end = _parse(
            request.query_params.get("to"),
            start + datetime.timedelta(days=7),
        )
        rows = coverage_gaps(start, end)
        return Response(
            {
                "from": start.isoformat(),
                "to": end.isoformat(),
                "timezone": campus_timezone(),
                "gaps": rows,
                "count": len(rows),
            }
        )
