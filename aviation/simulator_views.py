"""
Simulator fleet API (Phase 3, Sprint 15 — Part III §3.7).

Endpoints (tenant-scoped, mounted under /api/):

  GET/POST             /api/aviation/simulators/
  GET/PATCH/DELETE     /api/aviation/simulators/{id}/
  GET                  /api/aviation/simulators/board/          (usage)
  GET                  /api/aviation/simulators/utilisation/
  POST                 /api/aviation/simulators/{id}/book/       (409 + units)
  GET                  /api/aviation/simulator-sessions/
  POST                 /api/aviation/simulator-sessions/{booking_id}/log/
  POST                 /api/aviation/simulator-sessions/{booking_id}/cancel/
  GET/POST             /api/aviation/simulator-maintenance/
  GET/PATCH/DELETE     /api/aviation/simulator-maintenance/{id}/
  POST                 /api/aviation/simulator-maintenance/{id}/complete/
  GET                  /api/aviation/simulator-compliance/?user=&authority=

Authority model: **reading the fleet is open** to any authenticated user —
a student needs to see which simulator is free before they can ask for a
session (story S8). Writing the registry, booking for someone else,
maintenance and logging need ``schedule.manage``.

A refusal is data, not an authorization failure, in the same shape as the
Sprint 10 scheduling refusal and the Sprint 14 assignment refusal: **409**
with ``{code, detail, alternatives}`` — and here the alternatives are the
*other units of the same type* that are free right now.
"""

from __future__ import annotations

import logging
from datetime import date as date_type
from datetime import datetime

from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from academic.models.institution import Institution
from accounts.models import CustomUser
from aviation.services import simulators as sim_service
from aviation.services.institutions import resolve_write_institution
from aviation.services.scheduling import SchedulingRefusal
from aviation.simulator_models import Simulator, SimulatorMaintenance, SimulatorSession
from aviation.simulator_serializers import (
    MaintenanceCompletionSerializer,
    SimulatorBoardRowSerializer,
    SimulatorBookingRequestSerializer,
    SimulatorMaintenanceSerializer,
    SimulatorSerializer,
    SimulatorSessionLogSerializer,
    SimulatorSessionSerializer,
)

logger = logging.getLogger(__name__)


def _emit(event_key: str, payload: dict, event_id: str) -> None:
    """Fire a §4.7 outbound webhook (best-effort: a webhook fault must
    never roll back a maintenance write)."""
    try:
        from connectors.dispatch import emit

        emit(event_key, payload, event_id=event_id)
    except Exception:
        logger.exception("webhook emit failed for %s", event_key)


def _maintenance_payload(record: SimulatorMaintenance) -> dict:
    """The §4.7 maintenance event body — shared by scheduled/completed."""
    return {
        "maintenance_id": record.pk,
        "simulator": record.simulator.code,
        "kind": record.kind,
        "status": record.status,
        "scheduled_for": record.scheduled_for.isoformat(),
        "completed_at": (record.completed_at.isoformat() if record.completed_at else None),
        "next_due": (record.next_due.isoformat() if record.next_due else None),
        "duration_minutes": record.duration_minutes,
        "reference": record.reference,
        "notes": record.notes,
        "performed_by": (record.performed_by.email if record.performed_by_id else None),
    }


def _refusal(refusal) -> Response:
    return Response(
        refusal.as_dict()
        if hasattr(refusal, "as_dict")
        else {
            "code": refusal.code,
            "detail": refusal.detail,
            "alternatives": refusal.alternatives,
        },
        status=status.HTTP_409_CONFLICT,
    )


def _date_param(raw, fallback=None):
    if not raw:
        return fallback
    try:
        return date_type.fromisoformat(raw)
    except ValueError:
        return fallback


class SimulatorViewSet(viewsets.ModelViewSet):
    """The fleet registry. Reads are open; writes need ``schedule.manage``."""

    queryset = Simulator.objects.select_related("aircraft_type", "institution").all()
    serializer_class = SimulatorSerializer

    def get_permissions(self):
        # `board` and `utilisation` are reads: story S8 is a student seeing
        # which simulator is free *before* asking for a session.
        if self.action in ("list", "retrieve", "board", "utilisation"):
            return [IsAuthenticated()]
        return [self._manage()]

    @staticmethod
    def _manage():
        from aviation.api_views import schedule_manage

        return schedule_manage()

    def get_queryset(self):
        qs = super().get_queryset()
        params = self.request.query_params
        if code := params.get("code"):
            qs = qs.filter(code__iexact=code)
        if type_id := params.get("aircraft_type"):
            qs = qs.filter(aircraft_type_id=type_id)
        if level := params.get("qualification_level"):
            qs = qs.filter(qualification_level=level)
        if params.get("status"):
            qs = qs.filter(status=params["status"])
        if params.get("in_service") in ("1", "true", "True"):
            qs = qs.filter(is_active=True).exclude(status="retired")
        return qs

    def perform_create(self, serializer):
        """
        A unit belongs to the campus its type is registered with.

        ``institution`` is read-only on the serializer because the caller
        does not choose it: a simulator is registered where its type is, and
        a second campus's type cannot be silently filed under the first.
        """
        aircraft_type = serializer.validated_data.get("aircraft_type")
        institution = resolve_write_institution(
            fallback=(aircraft_type.institution if aircraft_type is not None else None),
            refusal="No institution exists to register a unit in.",
        )
        simulator = serializer.save(institution=institution)
        sim_service._audit(
            "aviation.simulator_registered",
            "simulator",
            simulator.pk,
            self.request.user,
            code=simulator.code,
            aircraft_type=simulator.aircraft_type_id,
            qualification_level=simulator.qualification_level,
        )

    # -- the dashboard -----------------------------------------------------

    @action(detail=False, methods=["get"])
    def board(self, request):
        """GET /simulators/board/ — live state for every unit.

        Open to any authenticated user: a student choosing a simulator is
        the case this exists for.
        """
        at = _at_param(request.query_params.get("at"))
        institution = _institution(request)
        payload = sim_service.fleet(at, institution=institution)
        payload["rows"] = SimulatorBoardRowSerializer(
            payload["rows"],
            many=True,
        ).data
        return Response(payload)

    @action(detail=False, methods=["get"])
    def utilisation(self, request):
        """GET /simulators/utilisation/?date= — booked against open hours."""
        on_day = _date_param(request.query_params.get("date"))
        return Response(sim_service.fleet_utilisation(on_day))

    # -- booking -----------------------------------------------------------

    @action(detail=True, methods=["post"])
    def book(self, request, pk=None):
        """
        POST /simulators/{id}/book/ — reserve a unit for a window.

        Runs the Sprint 10 gates, so a student without the type certificate,
        an instructor already flying, or a duty breach is refused exactly as
        in the aircraft scheduler. A conflict on *this unit* is answered with
        the other units of the same type that are free.
        """
        simulator = self.get_object()
        payload = SimulatorBookingRequestSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        data = payload.validated_data

        student = _user_or_none(data.get("student"))
        instructor = _user_or_none(data.get("instructor"))
        stage = _stage_or_none(data.get("stage"))
        if student is None and instructor is None:
            return Response(
                {"detail": "Name a student or an instructor to book for."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            booking, issues = sim_service.book_session(
                simulator=simulator,
                student=student,
                instructor=instructor,
                stage=stage,
                start=data["start_at"],
                end=data["end_at"],
                purpose=data.get("purpose", ""),
                notes=data.get("notes", ""),
                actor=request.user,
            )
        except (sim_service.SimulatorRefusal, SchedulingRefusal) as refusal:
            return _refusal(refusal)

        from aviation.scheduling_serializers import ResourceBookingSerializer

        body = ResourceBookingSerializer(booking).data
        body["duty_warnings"] = issues
        body["simulator"] = simulator.code
        return Response(body, status=status.HTTP_201_CREATED)


class SimulatorSessionViewSet(viewsets.ReadOnlyModelViewSet):
    """
    Logged sessions, and the two writes on them.

    ``log/`` takes the **booking** id, not the session id: a session is
    created by logging, so there is nothing to log *into* yet.
    """

    queryset = SimulatorSession.objects.select_related(
        "simulator",
        "booking",
        "booking__student",
        "booking__instructor",
        "log_entry",
    ).all()
    serializer_class = SimulatorSessionSerializer

    def get_permissions(self):
        if self.action in ("list", "retrieve"):
            return [IsAuthenticated()]
        return [self._manage()]

    @staticmethod
    def _manage():
        from aviation.api_views import schedule_manage

        return schedule_manage()

    def get_queryset(self):
        qs = super().get_queryset()
        user = self.request.user
        params = self.request.query_params
        # A student sees their own sessions; a scheduler sees the fleet's.
        if not sim_service.may_manage_fleet(user) or params.get("view") == "mine":
            qs = qs.filter(booking__student=user)
        if student := params.get("student"):
            qs = qs.filter(booking__student_id=student)
        if simulator := params.get("simulator"):
            qs = qs.filter(simulator_id=simulator)
        return qs

    @action(detail=False, methods=["post"], url_path=r"(?P<booking_id>\d+)/log")
    def log_session(self, request, booking_id=None):
        """POST /simulator-sessions/{booking_id}/log/ — write the hours."""
        from aviation.models import ResourceBooking

        booking = get_object_or_404(ResourceBooking, pk=booking_id)
        payload = SimulatorSessionLogSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        try:
            session = sim_service.log_session(
                booking=booking,
                actor=request.user,
                duration_minutes=payload.validated_data.get("duration_minutes"),
                scenario=payload.validated_data.get("scenario", ""),
                remarks=payload.validated_data.get("remarks", ""),
                role=payload.validated_data.get("role", "dual"),
            )
        except sim_service.SimulatorRefusal as refusal:
            return _refusal(refusal)
        return Response(
            SimulatorSessionSerializer(session).data,
            status=status.HTTP_201_CREATED,
        )

    @action(detail=False, methods=["post"], url_path=r"(?P<booking_id>\d+)/cancel")
    def cancel(self, request, booking_id=None):
        """POST /simulator-sessions/{booking_id}/cancel/ — release the unit."""
        from aviation.models import ResourceBooking

        booking = get_object_or_404(ResourceBooking, pk=booking_id)
        reason = (request.data.get("reason") or "").strip()
        try:
            sim_service.cancel_session(booking, reason=reason, actor=request.user)
        except sim_service.SimulatorRefusal as refusal:
            return _refusal(refusal)
        return Response(_booking_body(booking))


class SimulatorMaintenanceViewSet(viewsets.ModelViewSet):
    """Inspections, calibrations, repairs and qualification checks."""

    queryset = SimulatorMaintenance.objects.select_related(
        "simulator",
        "performed_by",
    ).all()
    serializer_class = SimulatorMaintenanceSerializer

    def get_permissions(self):
        if self.action in ("list", "retrieve"):
            return [IsAuthenticated()]
        return [self._manage()]

    @staticmethod
    def _manage():
        from aviation.api_views import schedule_manage

        return schedule_manage()

    def get_queryset(self):
        qs = super().get_queryset()
        params = self.request.query_params
        if simulator := params.get("simulator"):
            qs = qs.filter(simulator_id=simulator)
        if kind := params.get("kind"):
            qs = qs.filter(kind=kind)
        if status_filter := params.get("status"):
            qs = qs.filter(status=status_filter)
        if params.get("open") in ("1", "true", "True"):
            qs = qs.filter(status__in=("scheduled", "in_progress"))
        return qs

    def perform_create(self, serializer):
        record = serializer.save(
            performed_by=serializer.validated_data.get("performed_by") or self.request.user
        )
        sim_service._audit(
            "aviation.simulator_maintenance_created",
            "simulator_maintenance",
            record.pk,
            self.request.user,
            simulator=record.simulator_id,
            kind=record.kind,
            scheduled_for=record.scheduled_for.isoformat(),
        )
        if record.status == "completed":
            _emit(
                "maintenance.completed",
                _maintenance_payload(record),
                event_id=f"maintenance-completed-{record.pk}",
            )
        else:
            _emit(
                "maintenance.scheduled",
                _maintenance_payload(record),
                event_id=f"maintenance-scheduled-{record.pk}",
            )

    def perform_update(self, serializer):
        """A PATCH may complete a record (the serializer allows it); the
        completion event must fire on that path too, exactly once."""
        previous = serializer.instance.status
        record = serializer.save()
        if record.status == "completed" and previous != "completed":
            _emit(
                "maintenance.completed",
                _maintenance_payload(record),
                event_id=f"maintenance-completed-{record.pk}",
            )

    @action(detail=True, methods=["post"])
    def complete(self, request, pk=None):
        """
        POST /simulator-maintenance/{id}/complete/ — close it, and re-arm.

        ``next_due`` on the completion is what makes this tracking worth
        having: the next calibration is scheduled by finishing the last one,
        so nobody has to remember.
        """
        record = self.get_object()
        if record.status == "completed":
            return Response(
                {"detail": f"Record #{record.pk} is already completed."},
                status=status.HTTP_409_CONFLICT,
            )
        payload = MaintenanceCompletionSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        data = payload.validated_data

        record.status = "completed"
        record.completed_at = data.get("completed_at") or timezone.now()
        for field in ("next_due", "duration_minutes", "reference", "notes"):
            if field in data:
                setattr(record, field, data[field])
        record.performed_by = request.user
        record.save()
        sim_service._audit(
            "aviation.simulator_maintenance_completed",
            "simulator_maintenance",
            record.pk,
            request.user,
            simulator=record.simulator_id,
            next_due=record.next_due.isoformat() if record.next_due else None,
        )
        _emit(
            "maintenance.completed",
            _maintenance_payload(record),
            event_id=f"maintenance-completed-{record.pk}",
        )
        return Response(SimulatorMaintenanceSerializer(record).data)


class SimulatorComplianceView(APIView):
    """
    GET /api/aviation/simulator-compliance/?user=&authority=

    Simulator hours for one student against the configured authority's rule
    set. Your own record by default; another person's needs schedule.manage.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        from aviation.services.regulatory import authority_choices

        authorities = [row["code"] for row in authority_choices()]
        authority = (request.query_params.get("authority") or "easa").lower()
        if authority not in authorities:
            return Response(
                {"detail": f"Unknown authority '{authority}'.", "authorities": authorities},
                status=status.HTTP_400_BAD_REQUEST,
            )

        target_param = request.query_params.get("user")
        if not target_param:
            target = request.user
        else:
            if not sim_service.may_manage_fleet(request.user):
                return Response(
                    {
                        "detail": "Reading another student's simulator hours "
                        "requires schedule.manage."
                    },
                    status=status.HTTP_403_FORBIDDEN,
                )
            target = get_object_or_404(CustomUser, pk=target_param)

        payload = sim_service.student_compliance(target, authority)
        payload["authorities"] = authorities
        # ``sessions`` is already the *count*; the rows behind those hours
        # travel beside it rather than replacing it.
        payload["session_log"] = sim_service.student_sessions(target)
        payload["timezone"] = timezone.get_current_timezone_name()
        return Response(payload)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _at_param(raw):
    """
    Parse the board's ``?at=`` — an ISO 8601 instant, or a naive local time.

    The retry exists because a query string decodes ``+`` as a space, so
    ``?at=2026-10-04T10:00:00+01:00`` arrives as ``...T10:00:00 01:00`` and
    fails to parse. Silently ignoring it is the worst outcome: the caller
    asked to see the fleet at a moment and got *now* instead, with no way
    to tell from the response. The documented format now actually works.
    """
    if not raw:
        return None
    candidates = [raw]
    if " " in raw:
        head, _, tail = raw.rpartition(" ")
        candidates.append(f"{head}+{tail}")
    for candidate in candidates:
        try:
            parsed = datetime.fromisoformat(candidate)
        except ValueError:
            continue
        if timezone.is_naive(parsed):
            return timezone.make_aware(parsed)
        return parsed
    return None


def _institution(request):
    """
    An explicit ``?institution=`` scope, or ``None`` for the whole tenant.

    Deliberately not "the first institution": the schema is the tenant, and
    guessing a campus would hide every unit belonging to a second one.
    """
    if institution_id := request.query_params.get("institution"):
        return Institution.objects.filter(pk=institution_id).first()
    return None


def _user_or_none(pk):
    if not pk:
        return None
    return CustomUser.objects.filter(pk=pk).first()


def _stage_or_none(pk):
    if not pk:
        return None
    from aviation.models import TrainingStage

    return TrainingStage.objects.filter(pk=pk).first()


def _booking_body(booking):
    from aviation.scheduling_serializers import ResourceBookingSerializer

    return ResourceBookingSerializer(booking).data
