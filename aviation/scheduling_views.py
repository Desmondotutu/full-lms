"""
Sprint 10 — scheduling & resource management API (Phase 2).

Endpoints (tenant-scoped, mounted under /api/):

  GET/POST             /api/aviation/bookings/
  GET/PATCH/DELETE     /api/aviation/bookings/{id}/
  POST                 /api/aviation/bookings/{id}/cancel/
  GET                  /api/aviation/duty-status/?user=&date=
  GET/POST             /api/aviation/duty-policies/
  GET/PATCH/DELETE     /api/aviation/duty-policies/{id}/

Permissions: reads are authenticated (scoped to your own bookings unless
you hold schedule.manage); every write needs SCHEDULE_MANAGE — the Part
VII "owner of schedules" permission coordinators and tenant admins hold.
Students and instructors read their own slots and their own duty status.

Refusals (conflict / duty breach / missing type certificate / unmet
prerequisite) return **409** with ``{"code", "detail", "alternatives"}`` —
a scheduling refusal is data, not an authorization failure (same stance
as the Sprint 7 can_act probe).
"""

import contextlib
from datetime import date as date_type

from django.shortcuts import get_object_or_404
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from aviation.models import DutyTimePolicy, ResourceBooking
from aviation.scheduling_serializers import (
    DutyTimePolicySerializer,
    ResourceBookingSerializer,
)
from aviation.services.institutions import resolve_write_institution
from aviation.services.limits import duty_status
from aviation.services.scheduling import (
    SchedulingRefusal,
    validate_booking,
)
from core_platform.audit import AuditLogger
from core_platform.rbac import Permission, has_permission


def _audit(action: str, target_type: str, target_id, actor, **metadata) -> None:
    with contextlib.suppress(Exception):
        AuditLogger().log(
            actor=actor,
            action=action,
            target_type=target_type,
            target_id=target_id,
            metadata=metadata,
        )


def _refusal_response(refusal: SchedulingRefusal) -> Response:
    return Response(
        {
            "code": refusal.code,
            "detail": refusal.detail,
            "alternatives": refusal.alternatives,
        },
        status=status.HTTP_409_CONFLICT,
    )


def _may_schedule(user) -> bool:
    return has_permission(user, Permission.SCHEDULE_MANAGE)


class ResourceBookingViewSet(viewsets.ModelViewSet):
    """Conflict-checked bookings over aircraft, instructors and students.

    Query params on list: ``view=mine|all`` (default: all for
    schedulers, mine otherwise), ``date_from``/``date_to`` (start_at
    date), ``booking_type``, ``status``, ``student``, ``instructor``,
    ``aircraft_type``.
    """

    queryset = ResourceBooking.objects.select_related(
        "institution",
        "aircraft_type",
        "student",
        "instructor",
        "stage",
        "created_by",
    ).all()
    serializer_class = ResourceBookingSerializer
    permission_classes = [IsAuthenticated]

    def get_permissions(self):
        if self.action in ("list", "retrieve"):
            return [IsAuthenticated()]
        from aviation.api_views import schedule_manage

        return [schedule_manage()]

    # -- queryset scoping --------------------------------------------------

    def get_queryset(self):
        qs = super().get_queryset()
        user = self.request.user
        view = self.request.query_params.get("view", "")
        if not _may_schedule(user) or view == "mine":
            from django.db.models import Q

            qs = qs.filter(Q(student=user) | Q(instructor=user))
        booking_type = self.request.query_params.get("booking_type")
        if booking_type:
            qs = qs.filter(booking_type=booking_type)
        booking_status = self.request.query_params.get("status")
        if booking_status:
            qs = qs.filter(status=booking_status)
        for param, field in (
            ("student", "student_id"),
            ("instructor", "instructor_id"),
            ("aircraft_type", "aircraft_type_id"),
        ):
            value = self.request.query_params.get(param)
            if value:
                qs = qs.filter(**{field: value})
        date_from = self.request.query_params.get("date_from")
        if date_from:
            qs = qs.filter(start_at__date__gte=date_from)
        date_to = self.request.query_params.get("date_to")
        if date_to:
            qs = qs.filter(start_at__date__lte=date_to)
        return qs

    def list(self, request, *args, **kwargs):
        """Bookings, plus the zone their ``start_at``/``end_at`` are read in.

        The rows are instants and the page shows them on a wall clock; which
        wall clock is the campus's (``settings.TIME_ZONE``), the same answer
        the classroom and instructor boards give. Without it the board formats
        on the reader's laptop and a 10:00 slot reads as 11:00 one zone over.
        """
        from operations.services.classrooms import campus_timezone

        response = super().list(request, *args, **kwargs)
        # Pagination is on in this deployment, so the body is the
        # ``{count, next, previous, results}`` envelope; an unpaginated body is
        # a bare list and has nowhere to carry the key.
        if isinstance(response.data, dict):
            response.data["timezone"] = campus_timezone()
        return response

    # -- scheduling gates --------------------------------------------------

    @staticmethod
    def _merged(instance, validated_data: dict) -> dict:
        """Validated data overlaid on the existing row, for the gates."""
        out = {}
        for f in (
            "booking_type",
            "aircraft_type",
            "tail_number",
            "student",
            "instructor",
            "stage",
            "start_at",
            "end_at",
        ):
            if f in validated_data:
                out[f] = validated_data[f]
            elif instance is not None:
                out[f] = getattr(instance, f)
        out.setdefault("booking_type", "flight")
        return out

    def _run_gates(self, data: dict, *, instance=None, exclude_pk=None):
        """Returns duty warnings, or raises nothing — callers catch
        SchedulingRefusal and translate it to a 409 body."""
        merged = self._merged(instance, data)
        return validate_booking(
            start=merged["start_at"],
            end=merged["end_at"],
            booking_type=merged.get("booking_type", "flight"),
            aircraft_type=merged.get("aircraft_type"),
            tail_number=merged.get("tail_number", "") or "",
            student=merged.get("student"),
            instructor=merged.get("instructor"),
            stage=merged.get("stage"),
            exclude_pk=exclude_pk,
        )

    # -- write path --------------------------------------------------------

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            warnings = self._run_gates(serializer.validated_data)
        except SchedulingRefusal as refusal:
            return _refusal_response(refusal)
        self.perform_create(serializer)
        data = serializer.data
        data["duty_warnings"] = [w.as_dict() for w in warnings]
        return Response(data, status=status.HTTP_201_CREATED)

    def update(self, request, *args, **kwargs):
        partial = kwargs.pop("partial", False)
        instance = self.get_object()
        serializer = self.get_serializer(instance, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        try:
            warnings = self._run_gates(
                serializer.validated_data,
                instance=instance,
                exclude_pk=instance.pk,
            )
        except SchedulingRefusal as refusal:
            return _refusal_response(refusal)
        self.perform_update(serializer)
        data = serializer.data
        data["duty_warnings"] = [w.as_dict() for w in warnings]
        return Response(data)

    def perform_create(self, serializer):
        aircraft_type = serializer.validated_data.get("aircraft_type")
        institution = resolve_write_institution(
            fallback=(aircraft_type.institution if aircraft_type is not None else None),
            refusal="No institution exists to schedule into.",
        )
        booking = serializer.save(created_by=self.request.user, institution=institution)
        _audit(
            "aviation.booking_created",
            "resource_booking",
            booking.id,
            self.request.user,
            booking_type=booking.booking_type,
            start_at=booking.start_at.isoformat(),
            student_id=booking.student_id,
            instructor_id=booking.instructor_id,
        )
        if booking.booking_type == "simulator":
            # §4.7 outbound event — the direct API path for simulator
            # sessions (the service path emits inside ``book_session``).
            # Best-effort: a webhook fault must never fail a booked slot.
            try:
                from aviation.services.simulators import emit_session_scheduled

                emit_session_scheduled(booking)
            except Exception:  # noqa: BLE001 — side effects never crash the write
                pass

    def perform_update(self, serializer):
        booking = serializer.save()
        _audit(
            "aviation.booking_updated",
            "resource_booking",
            booking.id,
            self.request.user,
            status=booking.status,
            start_at=booking.start_at.isoformat(),
        )

    def perform_destroy(self, instance):
        _audit(
            "aviation.booking_deleted",
            "resource_booking",
            instance.id,
            self.request.user,
            start_at=instance.start_at.isoformat(),
        )
        instance.delete()

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        """POST /bookings/{id}/cancel/ — release the slot (audited).

        Body may carry {"reason": "..."} which is appended to the booking
        notes so the audit question "why was this cancelled" is answerable
        from the row itself.
        """
        booking = self.get_object()
        if booking.status != "scheduled":
            return Response(
                {
                    "detail": f"Booking #{booking.id} is {booking.status}; "
                    f"only scheduled bookings can be cancelled."
                },
                status=status.HTTP_409_CONFLICT,
            )
        reason = (request.data.get("reason") or "").strip()
        booking.status = "cancelled"
        if reason:
            booking.notes = f"{booking.notes}\n---\nCancelled: {reason}".strip()
        booking.save(update_fields=["status", "notes", "updated_at"])
        _audit(
            "aviation.booking_cancelled",
            "resource_booking",
            booking.id,
            request.user,
            reason=reason,
        )
        return Response(self.get_serializer(booking).data)


class SchedulePeopleView(APIView):
    """GET /api/aviation/schedule-people/?role=&search=

    The dispatcher's roster — who can be booked, and on which aircraft
    types they are certificated for (the Sprint 7 gate this scheduler
    enforces). Deliberately narrow fields, gated on schedule.manage: a
    training coordinator needs a pick list, not the user directory.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not _may_schedule(request.user):
            return Response(
                {"detail": "Only schedulers may browse the training roster."},
                status=status.HTTP_403_FORBIDDEN,
            )
        from django.db.models import Q

        from accounts.models.custom_user import CustomUser
        from aviation.models import AircraftTypeCertificate

        qs = CustomUser.objects.filter(is_active=True)
        roles = [
            r.strip() for r in (request.query_params.get("role") or "").split(",") if r.strip()
        ]
        if roles:
            qs = qs.filter(role__in=roles)
        search = (request.query_params.get("search") or "").strip()
        if search:
            qs = qs.filter(
                Q(email__icontains=search)
                | Q(first_name__icontains=search)
                | Q(last_name__icontains=search)
            )
        certificates: dict[int, list[str]] = {}
        for pilot_id, code in AircraftTypeCertificate.objects.values_list(
            "pilot_id", "aircraft_type__code"
        ):
            certificates.setdefault(pilot_id, []).append(code)

        results = []
        for person in qs.order_by("last_name", "first_name")[:200]:
            full = f"{person.first_name} {person.last_name}".strip()
            results.append(
                {
                    "id": person.id,
                    "email": person.email,
                    "name": full or person.email,
                    "role": person.role,
                    "type_codes": sorted(certificates.get(person.id, [])),
                }
            )
        return Response({"count": len(results), "results": results})


class DutyStatusView(APIView):
    """GET /api/aviation/duty-status/?user=&date=

    Your own duty ledger by default; another person's requires
    schedule.manage (the dispatcher's question). ``date`` (ISO) picks the
    day the windows are computed around, defaulting to today.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        user = request.user
        target_param = request.query_params.get("user")
        if target_param and str(target_param) != str(user.pk):
            if not _may_schedule(user):
                return Response(
                    {"detail": "Only schedulers may read another person's duty status."},
                    status=status.HTTP_403_FORBIDDEN,
                )
            from accounts.models.custom_user import CustomUser

            target = get_object_or_404(CustomUser, pk=target_param)
        else:
            target = user
        on_day = None
        date_param = request.query_params.get("date")
        if date_param:
            try:
                on_day = date_type.fromisoformat(date_param)
            except ValueError:
                return Response(
                    {"detail": "date must be ISO format (YYYY-MM-DD)."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        report = duty_status(target, on_day)
        report["user"] = target.email
        _audit(
            "aviation.duty_status_read",
            "duty_status",
            getattr(target, "id", None),
            request.user,
            date=report["date"],
        )
        return Response(report)


class DutyTimePolicyViewSet(viewsets.ModelViewSet):
    """The configurable limits (FAA/EASA-style). Reads are open to
    authenticated users so every dashboard can show the limits it enforces;
    authoring needs schedule.manage."""

    queryset = DutyTimePolicy.objects.select_related("institution", "created_by").all()
    serializer_class = DutyTimePolicySerializer
    permission_classes = [IsAuthenticated]

    def get_permissions(self):
        if self.action in ("list", "retrieve"):
            return [IsAuthenticated()]
        from aviation.api_views import schedule_manage

        return [schedule_manage()]

    def perform_create(self, serializer):
        policy = serializer.save(created_by=self.request.user)
        _audit(
            "aviation.duty_policy_created",
            "duty_time_policy",
            policy.id,
            self.request.user,
            name=policy.name,
            hard_block=policy.hard_block,
        )

    def perform_update(self, serializer):
        policy = serializer.save()
        _audit(
            "aviation.duty_policy_updated",
            "duty_time_policy",
            policy.id,
            self.request.user,
            is_active=policy.is_active,
        )

    def perform_destroy(self, instance):
        _audit(
            "aviation.duty_policy_deleted",
            "duty_time_policy",
            instance.id,
            self.request.user,
            name=instance.name,
        )
        instance.delete()
