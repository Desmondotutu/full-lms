"""
Live classroom API (Phase 3, Sprint 17 — Part III §3.3).

Endpoints (tenant-scoped, mounted under /api/):

  GET/POST             /api/live-sessions
  GET                  /api/live-sessions/{id}/
  POST                 /api/live-sessions/{id}/join/
  POST                 /api/live-sessions/{id}/end/
  POST                 /api/live-sessions/{id}/cancel/
  GET                  /api/live-sessions/{id}/attendance/
  GET/POST             /api/live-sessions/{id}/recordings/
  GET                  /api/live-sessions/{id}/recordings/{pk}/download/
  GET                  /api/live-providers/

The blueprint names ``POST /courses/{id}/live-sessions``; the offering id
travels in the body instead so one endpoint serves every course. A path
segment that must agree with a body field is a second thing to get wrong.

Two boundaries are enforced in the *service*, not here, so that a caller
reaching it over any other route gets the same answer:

- who may join a room, and
- who may play a recording.

Recording playback in particular is checked on every single read and never
handed out as a URL that bypasses it.
"""

from __future__ import annotations

from django.db.models import Q
from django.shortcuts import get_object_or_404
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response

from core_platform.rbac import Permission, has_permission

from .live_serializers import (
    RecordingUploadSerializer,
    ScheduleSessionSerializer,
)
from .models_live import LiveRecording, LiveSession
from .services_live import (
    LiveForbidden,
    LiveRefused,
    add_recording,
    attendance,
    cancel,
    end_session,
    join,
    providers,
    recordings,
    schedule,
    session_view,
)


class RequirePerm(BasePermission):
    """
    DRF permission-class form of the RBAC check.

    Defined here rather than imported from ``aviation`` so the LTI app does
    not depend on the aviation one; the engine is the shared thing.
    """

    def __init__(self, permission: Permission):
        self.permission = permission
        super().__init__()

    def has_permission(self, request, view) -> bool:
        user = request.user
        return bool(user and user.is_authenticated and has_permission(user, self.permission))


def _refusal(exc) -> Response:
    """
    403 when the refusal is about the *actor*, 409 when it is about the
    session. Getting this backwards tells a client to retry something that
    can never succeed.
    """
    if isinstance(exc, LiveForbidden):
        return Response(exc.as_dict(), status=status.HTTP_403_FORBIDDEN)
    return Response(exc.as_dict(), status=status.HTTP_409_CONFLICT)


class LiveSessionViewSet(viewsets.ViewSet):
    """
    Authentication here; authority in the service.

    Deliberately no DRF permission class beyond ``IsAuthenticated``.
    ``course.live_session.manage`` is a *course* permission — it is granted by
    a ``TeachingAssignment`` row against one offering — so a view-level check
    can only ask the system-level table, which both refuses the instructor who
    actually teaches the course and admits nobody with the right course role.
    The service asks the right question, and asking it in one place means a
    caller reaching it over any other route gets the same answer.
    """

    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return LiveSession.objects.select_related(
            "course_offering__course",
            "provider",
            "deployment",
        ).all()

    def list(self, request):
        """
        The caller's live classes.

        Scoped to what the caller may see: staff see everything in the
        tenant, and a student sees only the classes of courses they are on.
        Returning every class in the tenant to every student would leak the
        existence of a staff-only briefing.
        """
        qs = self.get_queryset()
        offering_id = request.query_params.get("course_offering")
        if offering_id:
            qs = qs.filter(course_offering_id=offering_id)

        user = request.user
        if not (user.is_staff or has_permission(user, Permission.LIVE_SESSION_MANAGE)):
            qs = qs.filter(
                Q(course_offering__enrollments__student=user) | Q(course_offering__instructor=user)
            ).distinct()
        # The rows carry instants; the zone they are read in is the campus's,
        # reported with them so a client does not format on the reader's laptop.
        from operations.services.classrooms import campus_timezone

        return Response(
            {
                "count": qs.count(),
                "timezone": campus_timezone(),
                "results": [session_view(s) for s in qs[:100]],
            }
        )

    def retrieve(self, request, pk=None):
        session = get_object_or_404(self.get_queryset(), pk=pk)
        return Response(session_view(session))

    @action(detail=False, methods=["get"], url_path="offerings")
    def offerings(self, request):
        """
        The offerings this caller may schedule a live class into.

        Scoped the same way the schedule check is: their own teaching
        assignments, plus anything staff may reach. An instructor who cannot
        see a course should not be able to type its id into a form either —
        the list and the check have to agree, or the form lies.
        """
        from django.db.models import Q

        from academic.models import CourseOffering

        user = request.user
        qs = CourseOffering.objects.select_related("course", "instructor")
        if not (user.is_staff or has_permission(user, Permission.CLASSROOM_MANAGE)):
            qs = qs.filter(Q(instructor=user) | Q(teaching_assignments__user=user)).distinct()
        return Response(
            {
                "results": [
                    {
                        "id": o.pk,
                        "course": getattr(o.course, "title", ""),
                        "code": getattr(o.course, "code", ""),
                        "section": o.section,
                    }
                    for o in qs.order_by("course__code", "section")[:100]
                ]
            }
        )

    def create(self, request):
        body = ScheduleSessionSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        from academic.models import CourseOffering

        offering = get_object_or_404(
            CourseOffering.objects.select_related("course"),
            pk=body.validated_data["course_offering"],
        )
        try:
            session = schedule(
                actor=request.user,
                offering=offering,
                provider_key=body.validated_data["provider"],
                title=body.validated_data["title"],
                starts_at=body.validated_data["starts_at"],
                duration_minutes=body.validated_data["duration_minutes"],
                agenda=body.validated_data.get("agenda", ""),
                student_recording_access=body.validated_data.get("student_recording_access", False),
            )
        except (LiveRefused, LiveForbidden) as exc:
            return _refusal(exc)
        return Response(session_view(session), status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    def join(self, request, pk=None):
        """The one-click join. Returns where to send the browser."""
        session = get_object_or_404(self.get_queryset(), pk=pk)
        try:
            result = join(actor=request.user, session=session)
        except (LiveRefused, LiveForbidden) as exc:
            return _refusal(exc)
        return Response(result)

    @action(detail=True, methods=["post"])
    def end(self, request, pk=None):
        session = get_object_or_404(self.get_queryset(), pk=pk)
        try:
            session = end_session(actor=request.user, session=session)
        except (LiveRefused, LiveForbidden) as exc:
            return _refusal(exc)
        return Response(session_view(session))

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        session = get_object_or_404(self.get_queryset(), pk=pk)
        try:
            session = cancel(
                actor=request.user, session=session, reason=str(request.data.get("reason", ""))
            )
        except (LiveRefused, LiveForbidden) as exc:
            return _refusal(exc)
        return Response(session_view(session))

    @action(detail=True, methods=["get"])
    def attendance(self, request, pk=None):
        """The register: who the launch records say turned up, and who did not."""
        session = get_object_or_404(self.get_queryset(), pk=pk)
        try:
            return Response(attendance(actor=request.user, session=session))
        except (LiveRefused, LiveForbidden) as exc:
            return _refusal(exc)

    @action(detail=True, methods=["get", "post"])
    def recordings(self, request, pk=None):
        session = get_object_or_404(self.get_queryset(), pk=pk)
        if request.method == "GET":
            try:
                return Response(recordings(actor=request.user, session=session))
            except (LiveRefused, LiveForbidden) as exc:
                return _refusal(exc)

        body = RecordingUploadSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        try:
            recording = add_recording(
                actor=request.user,
                session=session,
                title=body.validated_data.get("title", ""),
                provider_recording_id=body.validated_data.get("provider_recording_id", ""),
                file=body.validated_data.get("file"),
                duration_seconds=body.validated_data.get("duration_seconds", 0),
                available_at=body.validated_data.get("available_at"),
            )
        except (LiveRefused, LiveForbidden) as exc:
            return _refusal(exc)
        return Response(
            {
                "id": recording.pk,
                "title": recording.title,
                "state": recording.state,
                "is_playable": recording.is_playable,
            },
            status=status.HTTP_201_CREATED,
        )

    @action(detail=True, methods=["get"], url_path=r"recordings/(?P<recording_id>\d+)/download")
    def download_recording(self, request, pk=None, recording_id=None):
        """
        Stream a recording — gated by the service on every request.

        There is no signed URL and no bypass: a link to this endpoint is only
        as good as the permissions of whoever opens it.
        """
        from django.http import FileResponse

        from .services_live import can_play

        session = get_object_or_404(self.get_queryset(), pk=pk)
        recording = get_object_or_404(
            LiveRecording.objects.select_related(
                "session__course_offering",
                "session__provider",
            ),
            pk=recording_id,
            session=session,
        )
        allowed, why = can_play(request.user, recording)
        if not allowed:
            # 403 for a policy refusal, 404 would hide that the file exists.
            return Response(
                {"code": "recording_unavailable", "detail": why}, status=status.HTTP_403_FORBIDDEN
            )
        if not recording.file:
            return Response(
                {"code": "no_file", "detail": "This recording has no stored file yet."},
                status=status.HTTP_409_CONFLICT,
            )
        response = FileResponse(
            recording.file.open("rb"), content_type=recording.mime_type or "video/mp4"
        )
        response["Content-Disposition"] = f'inline; filename="{recording.title}.mp4"'
        return response


class LiveProviderViewSet(viewsets.ViewSet):
    permission_classes = [IsAuthenticated]

    def list(self, request):
        only_available = request.query_params.get("available") == "1"
        return Response({"results": providers(only_available=only_available)})
