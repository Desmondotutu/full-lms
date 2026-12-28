"""Hospitality & Property API (mounted under /api/hospitality/)."""

from __future__ import annotations

from django.db.models import Q
from django.utils import timezone
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from hospitality import services
from hospitality.models import (
    Booking,
    Contact,
    HospitalityAsset,
    HousekeepingTask,
    Inquiry,
)
from hospitality.serializers import (
    BookingSerializer,
    ContactSerializer,
    HospitalityAssetSerializer,
    HousekeepingTaskSerializer,
    InquirySerializer,
)


class IsHospitalityStaff(BasePermission):
    """Hospitality desk: admins + explicitly granted users only.

    28 Dec 2026 ruling — no is_staff blanket and no teaching/coordinator
    role list. Access is the ``hospitality.manage`` permission:
    institution_admin/platform_admin hold it by default; anyone else
    needs an explicit grant (admin assigns a CustomRole carrying it).
    """

    message = "Only administrators and explicitly granted users may use this desk."

    def has_permission(self, request, view):
        from core_platform.rbac import Permission, has_permission

        user = request.user
        return bool(
            user
            and user.is_authenticated
            and has_permission(user, Permission.HOSPITALITY_MANAGE)
        )


def _error(exc):
    if isinstance(exc, PermissionError):
        return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
    if isinstance(exc, ValueError):
        return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    raise exc


class ContactViewSet(viewsets.ModelViewSet):
    queryset = Contact.objects.all()
    serializer_class = ContactSerializer
    permission_classes = [IsAuthenticated, IsHospitalityStaff]

    def get_queryset(self):
        qs = super().get_queryset()
        search = self.request.query_params.get("search")
        if search:
            qs = qs.filter(
                Q(full_name__icontains=search)
                | Q(email__icontains=search)
                | Q(phone__icontains=search)
            )
        return qs.order_by("full_name", "id")

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = dict(serializer.validated_data)
        full_name = data.pop("full_name")
        email = data.pop("email", "")
        phone = data.pop("phone", "")
        contact, created = services.upsert_contact(
            full_name=full_name,
            email=email,
            phone=phone,
            actor=request.user,
            **data,
        )
        services._audit(
            "hospitality.contact_created" if created else "hospitality.contact_reused",
            "contact",
            contact.id,
            request.user,
            full_name=contact.full_name,
        )
        return Response(
            ContactSerializer(contact).data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )

    @action(detail=True, methods=["post"])
    def verify(self, request, pk=None):
        contact = self.get_object()
        try:
            contact = services.verify_contact_identity(
                contact,
                doc_type=request.data.get("doc_type", ""),
                doc_number=request.data.get("doc_number", ""),
                actor=request.user,
            )
        except Exception as exc:  # noqa: BLE001
            return _error(exc)
        return Response(ContactSerializer(contact).data)


class InquiryViewSet(viewsets.ModelViewSet):
    queryset = Inquiry.objects.select_related("contact").all()
    serializer_class = InquirySerializer
    permission_classes = [IsAuthenticated, IsHospitalityStaff]

    def get_queryset(self):
        qs = super().get_queryset()
        params = self.request.query_params
        if stage := params.get("stage"):
            qs = qs.filter(stage=stage)
        if params.get("action_required") in ("1", "true", "True"):
            qs = qs.filter(action_required=True)
        if contact_id := params.get("contact"):
            qs = qs.filter(contact_id=contact_id)
        return qs.order_by("-received_at", "-id")

    def perform_create(self, serializer):
        serializer.save(created_by=self.request.user)

    @action(detail=True, methods=["post"])
    def triage(self, request, pk=None):
        inquiry = self.get_object()
        try:
            inquiry = services.triage_inquiry(
                inquiry,
                stage=request.data.get("stage", ""),
                closed_reason=request.data.get("closed_reason", ""),
                actor=request.user,
            )
        except Exception as exc:  # noqa: BLE001
            return _error(exc)
        return Response(InquirySerializer(inquiry).data)


class HospitalityAssetViewSet(viewsets.ModelViewSet):
    queryset = HospitalityAsset.objects.all()
    serializer_class = HospitalityAssetSerializer
    permission_classes = [IsAuthenticated, IsHospitalityStaff]

    def get_queryset(self):
        qs = super().get_queryset()
        params = self.request.query_params
        if category := params.get("category"):
            qs = qs.filter(category=category)
        if status_filter := params.get("status"):
            qs = qs.filter(status=status_filter)
        if params.get("active") in ("1", "true", "True"):
            qs = qs.filter(is_active=True)
        search = params.get("search")
        if search:
            qs = qs.filter(Q(name__icontains=search) | Q(location__icontains=search))
        return qs.order_by("category", "name", "id")

    def perform_create(self, serializer):
        asset = serializer.save()
        services._audit(
            "hospitality.asset_created",
            "asset",
            asset.id,
            self.request.user,
            name=asset.name,
        )

    @action(detail=True, methods=["post"])
    def reserve(self, request, pk=None):
        try:
            asset = services.reserve_asset(self.get_object(), request.user)
        except Exception as exc:  # noqa: BLE001
            return _error(exc)
        return Response(HospitalityAssetSerializer(asset).data)

    @action(detail=True, methods=["post"])
    def release(self, request, pk=None):
        try:
            asset = services.release_asset(self.get_object(), request.user)
        except Exception as exc:  # noqa: BLE001
            return _error(exc)
        return Response(HospitalityAssetSerializer(asset).data)



class BookingViewSet(viewsets.ModelViewSet):
    queryset = Booking.objects.select_related("contact", "asset").all()
    serializer_class = BookingSerializer
    permission_classes = [IsAuthenticated, IsHospitalityStaff]

    def get_queryset(self):
        qs = super().get_queryset()
        params = self.request.query_params
        if stage := params.get("stage"):
            qs = qs.filter(stage=stage)
        if asset_id := params.get("asset"):
            qs = qs.filter(asset_id=asset_id)
        if contact_id := params.get("contact"):
            qs = qs.filter(contact_id=contact_id)
        if params.get("today") in ("1", "true", "True"):
            today = timezone.localdate()
            qs = qs.filter(
                checkin_window_start__date__lte=today, checkin_window_end__date__gte=today
            )
        return qs.order_by("-checkin_window_start", "-id")

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        try:
            booking = services.create_booking(
                contact=data["contact"],
                asset=data["asset"],
                checkin_window_start=data["checkin_window_start"],
                checkin_window_end=data["checkin_window_end"],
                training_session_ref=data.get("training_session_ref", ""),
                trainee=data.get("trainee"),
                notes=data.get("notes", ""),
                actor=request.user,
            )
        except Exception as exc:  # noqa: BLE001
            return _error(exc)
        return Response(
            BookingSerializer(booking).data,
            status=status.HTTP_201_CREATED,
        )

    def _transition(self, request, fn, **kwargs):
        booking = self.get_object()
        try:
            booking = fn(booking, request.user, **kwargs)
        except Exception as exc:  # noqa: BLE001
            return _error(exc)
        return Response(BookingSerializer(booking).data)

    @action(detail=True, methods=["post"])
    def confirm(self, request, pk=None):
        return self._transition(request, services.confirm_booking)

    @action(detail=True, methods=["post"])
    def checkin(self, request, pk=None):
        return self._transition(request, services.checkin_booking)

    @action(detail=True, methods=["post"])
    def checkout(self, request, pk=None):
        return self._transition(
            request,
            services.checkout_booking,
            damage_found=bool(request.data.get("damage_found", False)),
            audit_notes=request.data.get("audit_notes", ""),
        )

    @action(detail=True, methods=["post"], url_path="no-show")
    def no_show(self, request, pk=None):
        return self._transition(request, services.no_show_booking)

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        return self._transition(
            request,
            services.cancel_booking,
            reason=request.data.get("reason", ""),
        )


class HousekeepingTaskViewSet(viewsets.ModelViewSet):
    queryset = HousekeepingTask.objects.select_related("asset", "booking").all()
    serializer_class = HousekeepingTaskSerializer
    permission_classes = [IsAuthenticated, IsHospitalityStaff]

    def get_queryset(self):
        qs = super().get_queryset()
        params = self.request.query_params
        if status_filter := params.get("status"):
            qs = qs.filter(status=status_filter)
        if asset_id := params.get("asset"):
            qs = qs.filter(asset_id=asset_id)
        return qs.order_by("status", "-created_at", "-id")

    @action(detail=True, methods=["post"])
    def complete(self, request, pk=None):
        try:
            task = services.complete_task(self.get_object(), request.user)
        except Exception as exc:  # noqa: BLE001
            return _error(exc)
        return Response(HousekeepingTaskSerializer(task).data)


class FrontDeskView(APIView):
    """GET /api/hospitality/frontdesk/ — arrivals, in-house, departures, tasks."""

    permission_classes = [IsAuthenticated, IsHospitalityStaff]

    def get(self, request):
        board = services.frontdesk_board()
        return Response(
            {
                "date": board["date"],
                "arrivals": BookingSerializer(board["arrivals"], many=True).data,
                "in_house": BookingSerializer(board["in_house"], many=True).data,
                "departures": BookingSerializer(board["departures"], many=True).data,
                "open_tasks": HousekeepingTaskSerializer(
                    board["open_tasks"],
                    many=True,
                ).data,
            }
        )


class HospitalitySummaryView(APIView):
    """GET /api/hospitality/summary/ — occupancy and inquiry counters."""

    permission_classes = [IsAuthenticated, IsHospitalityStaff]

    def get(self, request):
        assets = HospitalityAsset.objects.filter(is_active=True)
        total = assets.count()
        occupied = assets.filter(status="occupied").count()
        reserved = assets.filter(status="reserved").count()
        available = assets.filter(status="available").count()
        maintenance = assets.filter(status="maintenance").count()
        return Response(
            {
                "assets_total": total,
                "assets_available": available,
                "assets_reserved": reserved,
                "assets_occupied": occupied,
                "assets_maintenance": maintenance,
                "occupancy_percent": round(occupied * 100 / total, 1) if total else 0.0,
                "open_inquiries": Inquiry.objects.filter(
                    stage__in=("new", "in_progress", "wants_to_book"),
                ).count(),
                "bookings_pending": Booking.objects.filter(stage="pending").count(),
                "bookings_confirmed": Booking.objects.filter(stage="confirmed").count(),
                "in_house": Booking.objects.filter(stage="checked_in").count(),
                "open_tasks": HousekeepingTask.objects.filter(
                    status__in=("open", "in_progress"),
                ).count(),
            }
        )
