"""
Classroom & session management API (Phase 3, Sprint 13 — §3.5).

Endpoints (tenant-scoped, mounted under /api/):

  GET/POST        /api/operations/classrooms/
  GET             /api/operations/classrooms/{id}/availability/?date=
  GET/POST        /api/operations/classroom-bookings/
  POST            /api/operations/classroom-bookings/book/   (409 + alternatives)
  POST            /api/operations/classroom-bookings/{id}/cancel/
  POST            /api/operations/classroom-bookings/{id}/complete/
  GET             /api/operations/classroom-conflicts/?date=
  GET             /api/operations/room-calendar/?days=

Authority model: reading the estate is open to any authenticated user of the
institution (a student needs to see which room their class is in); **writing**
needs ``schedule.manage`` — coordinators, course admins and admins. A clash
is a **409** carrying the overlapping session *and* one-click alternatives;
a room too small or a booking in the past is a 400.
"""

from __future__ import annotations

import datetime

from django.db.models import Count, Prefetch, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from academic.models.institution import Institution
from core_platform.rbac import Permission, has_permission
from operations.classroom_models import Classroom, ClassroomBooking
from operations.classroom_serializers import (
    AvailabilitySerializer,
    BookingCreateSerializer,
    CancelBookingSerializer,
    ClassroomBookingSerializer,
    ClassroomSerializer,
    DayConflictSerializer,
)
from operations.instructor_models import ClassroomInstructorAssignment
from operations.services.classrooms import (
    BookingConflict,
    availability,
    calendar_feed,
    campus_timezone,
    create_booking,
    day_conflicts,
    notify_booking_change,
)


def _audit(action: str, target_type: str, target_id, actor, **metadata) -> None:
    try:
        from core_platform.audit import AuditLogger

        AuditLogger().log(
            actor=actor,
            action=action,
            target_type=target_type,
            target_id=target_id,
            metadata=metadata,
        )
    except Exception:
        pass


def _default_institution():
    return Institution.objects.first()


class RoomBooker(BasePermission):
    """Writing the estate needs schedule.manage; reading does not."""

    message = (
        "Only training coordinators, course admins or administrators may book or change classrooms."
    )

    def has_permission(self, request, view) -> bool:
        if request.method in ("GET", "HEAD", "OPTIONS"):
            return True
        return has_permission(request.user, Permission.SCHEDULE_MANAGE)


def _room_counts():
    """Total and upcoming booking counts per room, in two queries."""
    now = timezone.now()
    totals = dict(
        Classroom.objects.annotate(booking_count=Count("bookings", distinct=True)).values_list(
            "id", "booking_count"
        )
    )
    upcoming = dict(
        Classroom.objects.filter(
            bookings__status="scheduled",
            bookings__start_at__gte=now,
        )
        .annotate(n=Count("bookings"))
        .values_list("id", "n")
    )
    return totals, upcoming


class ClassroomViewSet(viewsets.ModelViewSet):
    """The room registry — physical, virtual and hybrid rooms."""

    queryset = Classroom.objects.select_related("institution").all()
    serializer_class = ClassroomSerializer
    permission_classes = [IsAuthenticated, RoomBooker]

    def get_queryset(self):
        qs = super().get_queryset()
        params = self.request.query_params
        if room_type := params.get("room_type"):
            qs = qs.filter(room_type=room_type)
        if params.get("active") in ("1", "true", "True"):
            qs = qs.filter(is_active=True)
        search = params.get("search")
        if search:
            qs = qs.filter(
                Q(code__icontains=search)
                | Q(name__icontains=search)
                | Q(location__icontains=search)
            )
        return qs

    def get_serializer_context(self):
        context = super().get_serializer_context()
        totals, upcoming = _room_counts()
        context["booking_counts"] = totals
        context["upcoming_counts"] = upcoming
        return context

    def list(self, request, *args, **kwargs):
        """
        Attach the booking counters the registry grid shows.

        DRF serialises to plain dicts, so the counters are stamped onto the
        rendered rows rather than being annotated into the queryset twice.
        """
        page = super().list(request, *args, **kwargs)
        totals, upcoming = _room_counts()
        results = (
            page.data.get("results")
            if isinstance(page.data, dict) and "results" in page.data
            else page.data
        )
        for row in results:
            row["booking_count"] = totals.get(row["id"], 0)
            row["upcoming_count"] = upcoming.get(row["id"], 0)
        return page

    def perform_create(self, serializer):
        institution = serializer.validated_data.get("institution") or _default_institution()
        room = serializer.save(institution=institution)
        _audit(
            "operations.classroom_created",
            "classroom",
            room.id,
            self.request.user,
            code=room.code,
            capacity=room.capacity,
        )

    def perform_update(self, serializer):
        room = serializer.save()
        _audit(
            "operations.classroom_updated", "classroom", room.id, self.request.user, code=room.code
        )

    def perform_destroy(self, instance):
        if instance.bookings.filter(status="scheduled").exists():
            from rest_framework.exceptions import ValidationError

            raise ValidationError(
                {
                    "detail": f"{instance.code} still has scheduled bookings; cancel "
                    "or move them before retiring the room."
                }
            )
        _audit(
            "operations.classroom_deleted",
            "classroom",
            instance.id,
            self.request.user,
            code=instance.code,
        )
        instance.delete()

    @action(detail=True, methods=["get"])
    def availability(self, request, pk=None):
        """GET /classrooms/{id}/availability/?date=YYYY-MM-DD"""
        room = self.get_object()
        raw = request.query_params.get("date")
        day = datetime.date.fromisoformat(raw) if raw else timezone.localdate()
        return Response(availability(room, day))


class ClassroomBookingViewSet(viewsets.ModelViewSet):
    """
    Sessions holding a room.

    ``book/`` is the write path the UI uses: it runs the conflict check in the
    service and answers **409** with the overlapping booking plus
    alternatives. The plain ``create/`` stays available for imports.
    """

    queryset = (
        ClassroomBooking.objects.select_related(
            "classroom",
            "instructor",
            "course_offering",
            "created_by",
        )
        .prefetch_related(
            # The roster rides along with the booking, and each assignment's
            # start/end are properties that reach back through its booking.
            Prefetch(
                "assignments",
                queryset=ClassroomInstructorAssignment.objects.select_related(
                    "instructor",
                    "booking",
                ),
            ),
        )
        .all()
    )
    serializer_class = ClassroomBookingSerializer
    permission_classes = [IsAuthenticated, RoomBooker]

    def get_queryset(self):
        qs = super().get_queryset()
        params = self.request.query_params
        if status_filter := params.get("status"):
            qs = qs.filter(status=status_filter)
        if room_id := params.get("classroom"):
            qs = qs.filter(classroom_id=room_id)
        if instructor_id := params.get("instructor"):
            qs = qs.filter(instructor_id=instructor_id)
        if params.get("upcoming") in ("1", "true", "True"):
            qs = qs.filter(status="scheduled", start_at__gte=timezone.now())
        if window := params.get("from"):
            day = datetime.date.fromisoformat(window)
            start = timezone.make_aware(datetime.datetime.combine(day, datetime.time.min))
            qs = qs.filter(start_at__lt=start + datetime.timedelta(days=1))
        return qs.order_by("start_at")

    def perform_create(self, serializer):
        booking = serializer.save(created_by=self.request.user)
        _audit(
            "operations.classroom_booking_created",
            "classroom_booking",
            booking.id,
            self.request.user,
            classroom=booking.classroom.code,
            title=booking.title,
            start_at=booking.start_at.isoformat(),
        )
        notify_booking_change(booking, self.request.user)

    @action(detail=False, methods=["post"])
    def book(self, request):
        """
        POST /classroom-bookings/book/ — conflict-checked, with alternatives.

        A clash is a 409 whose body carries the overlapping booking and a list
        of rooms and slots that are actually free.
        """
        payload = BookingCreateSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        data = payload.validated_data

        classroom = get_object_or_404(
            Classroom,
            pk=data["classroom_id"],
            is_active=True,
        )
        instructor = None
        if data.get("instructor_id"):
            from accounts.models.custom_user import CustomUser

            instructor = get_object_or_404(CustomUser, pk=data["instructor_id"])
        offering = None
        if data.get("course_offering_id"):
            from academic.models.offering import CourseOffering

            offering = get_object_or_404(CourseOffering, pk=data["course_offering_id"])

        try:
            booking = create_booking(
                classroom=classroom,
                title=data["title"],
                start_at=data["start_at"],
                end_at=data["end_at"],
                session_type=data["session_type"],
                actor=request.user,
                expected_attendance=data.get("expected_attendance", 0),
                course_offering=offering,
                instructor=instructor,
                meeting_url=data.get("meeting_url", ""),
                notes=data.get("notes", ""),
            )
        except BookingConflict as exc:
            return Response(exc.as_dict(), status=status.HTTP_409_CONFLICT)
        except ValueError as exc:
            return Response(
                {"code": "invalid", "detail": str(exc)},
                status=status.HTTP_400_BAD_REQUEST,
            )

        _audit(
            "operations.classroom_booking_created",
            "classroom_booking",
            booking.id,
            request.user,
            classroom=classroom.code,
            title=booking.title,
            start_at=booking.start_at.isoformat(),
        )
        notify_booking_change(booking, request.user)
        return Response(
            ClassroomBookingSerializer(booking).data,
            status=status.HTTP_201_CREATED,
        )

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        """POST /classroom-bookings/{id}/cancel/ — releases the slot."""
        booking = self.get_object()
        if booking.status == "cancelled":
            return Response(
                {"code": "already_cancelled", "detail": f"“{booking.title}” is already cancelled."},
                status=status.HTTP_409_CONFLICT,
            )
        payload = CancelBookingSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        booking.cancel(request.user, payload.validated_data.get("reason", ""))
        _audit(
            "operations.classroom_booking_cancelled",
            "classroom_booking",
            booking.id,
            request.user,
            classroom=booking.classroom.code,
            reason=payload.validated_data.get("reason", ""),
        )
        notify_booking_change(booking, request.user, cancelled=True)
        return Response(ClassroomBookingSerializer(booking).data)

    @action(detail=True, methods=["post"])
    def complete(self, request, pk=None):
        """POST /classroom-bookings/{id}/complete/ — closes out a finished session."""
        booking = self.get_object()
        if booking.status != "scheduled":
            return Response(
                {
                    "code": "not_scheduled",
                    "detail": f"“{booking.title}” is {booking.status}; only a "
                    "scheduled booking can be completed.",
                },
                status=status.HTTP_409_CONFLICT,
            )
        booking.status = "completed"
        booking.save(update_fields=["status", "updated_at"])
        _audit(
            "operations.classroom_booking_completed",
            "classroom_booking",
            booking.id,
            request.user,
            classroom=booking.classroom.code,
        )
        return Response(ClassroomBookingSerializer(booking).data)


class ClassroomAvailabilityView(APIView):
    """GET /api/operations/classrooms/{id}/availability/ (flat form)."""

    permission_classes = [IsAuthenticated]

    def get(self, request, classroom_id):
        room = get_object_or_404(Classroom, pk=classroom_id)
        raw = request.query_params.get("date")
        day = datetime.date.fromisoformat(raw) if raw else timezone.localdate()
        return Response(AvailabilitySerializer(availability(room, day)).data)


class ClassroomConflictView(APIView):
    """
    GET /api/operations/classroom-conflicts/?date=

    Overlaps inside one room that ``ClassroomBooking.clean`` should have
    prevented. A genuine audit aid — it surfaces imports and direct writes.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        raw = request.query_params.get("date")
        day = datetime.date.fromisoformat(raw) if raw else timezone.localdate()
        rows = day_conflicts(day)
        return Response(
            {
                "date": day.isoformat(),
                "timezone": campus_timezone(),
                "count": len(rows),
                "conflicts": DayConflictSerializer(rows, many=True).data,
            }
        )


class RoomCalendarView(APIView):
    """GET /api/operations/room-calendar/?days=30"""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        try:
            days = int(request.query_params.get("days", 30))
        except (TypeError, ValueError):
            days = 30
        days = max(1, min(days, 365))
        feed = calendar_feed(days)
        return Response(
            {
                "days": days,
                "timezone": campus_timezone(),
                "entries": feed,
                "count": len(feed),
            }
        )
