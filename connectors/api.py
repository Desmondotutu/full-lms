"""
Connector REST API.

The refusals carry the same discipline as the standards proxy: 403 names
the unauthorised system, 400 lists the capabilities a system *does*
have, 502 means an authorised system with no installed adapter (a
platform bug, not the caller's), and 404 for objects that do not exist.
"""

from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from core_platform.audit import AuditEventSeverity
from core_platform.rbac import Permission, has_permission
from operations.classroom_models import ClassroomBooking  # noqa: F401 (loaded for FK resolution)

from . import framework, services
from .models import ExternalConnector


def _audit(user, action, target_id, request=None, **metadata):
    from core_platform.audit import AuditLogger

    AuditLogger().log(
        actor=user, action=action, target_type="connector",
        target_id=str(target_id), severity=AuditEventSeverity.INFO,
        request=request, metadata=metadata)


class ConnectorListView(APIView):
    """GET /api/connectors/ — configured connectors and their state."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not has_permission(request.user, Permission.TENANT_MANAGE):
            return Response({"detail": "Needs tenant.manage."},
                            status=status.HTTP_403_FORBIDDEN)
        rows = ExternalConnector.objects.all().order_by("system")
        return Response({"results": [
            {"id": r.id, "system": r.system,
             "label": r.get_system_display(),
             "is_authorised": r.is_authorised,
             "last_sync_at": r.last_sync_at,
             "mappings": r.mappings.count()}
            for r in rows
        ]})


class ConnectorSyncView(APIView):
    """POST /api/connectors/<system>/sync/ — run one sync."""

    permission_classes = [IsAuthenticated]

    def post(self, request, system):
        if not has_permission(request.user, Permission.TENANT_MANAGE):
            return Response({"detail": "Needs tenant.manage."},
                            status=status.HTTP_403_FORBIDDEN)

        direction = request.data.get("direction", "pull")
        entity = request.data.get("entity", "")
        if direction not in ("pull", "push"):
            return Response({"detail": "direction must be pull or push."},
                            status=status.HTTP_400_BAD_REQUEST)
        if not entity:
            return Response({"detail": "entity is required."},
                            status=status.HTTP_400_BAD_REQUEST)

        connector = ExternalConnector.objects.filter(system=system).first()
        if connector is None:
            return Response(
                {"detail": f"No connector configured for '{system}'.",
                 "code": "not_configured"},
                status=status.HTTP_404_NOT_FOUND)

        try:
            report = services.apply_sync(
                connector, direction=direction, entity=entity,
                actor=request.user, request=request)
        except framework.NotAuthorised as exc:
            return Response(
                {"detail": exc.detail, "code": exc.code,
                 "remediation": exc.remediation},
                status=status.HTTP_403_FORBIDDEN)
        except framework.CapabilityUnsupported as exc:
            return Response(
                {"detail": exc.detail, "code": exc.code,
                 "remediation": exc.remediation},
                status=status.HTTP_400_BAD_REQUEST)
        except framework.ConnectorError as exc:
            return Response(
                {"detail": exc.detail, "code": exc.code,
                 "remediation": exc.remediation},
                status=status.HTTP_502_BAD_GATEWAY)

        return Response(report)


class RosterImportView(APIView):
    """POST /api/connectors/<system>/import-roster/ — SIS → enrollments."""

    permission_classes = [IsAuthenticated]

    def post(self, request, system):
        from academic.models.course import CourseOffering

        if not has_permission(request.user, Permission.ENROLLMENT_MANAGE):
            return Response({"detail": "Needs enrollment.manage."},
                            status=status.HTTP_403_FORBIDDEN)
        offering_id = request.data.get("offering")
        offering = (CourseOffering.objects.filter(pk=offering_id).first()
                    if offering_id else None)
        if offering is None:
            return Response({"detail": "Not found."},
                            status=status.HTTP_404_NOT_FOUND)

        connector = ExternalConnector.objects.filter(system=system).first()
        if connector is None:
            return Response({"detail": "Not found."},
                            status=status.HTTP_404_NOT_FOUND)
        if not connector.is_authorised:
            return Response(
                {"detail": f"{connector.get_system_display()} is not "
                           f"authorised for this tenant.",
                 "code": "not_authorised",
                 "remediation": {"action": "authorise_account",
                                 "system": connector.system}},
                status=status.HTTP_403_FORBIDDEN)
        try:
            framework.get_adapter(connector)
        except framework.ConnectorError as exc:
            return Response(
                {"detail": exc.detail, "code": exc.code,
                 "remediation": exc.remediation},
                status=status.HTTP_502_BAD_GATEWAY)

        report = services.import_roster(
            connector, offering, actor=request.user, request=request)
        return Response(report)


class WebhookIngestView(APIView):
    """
    POST /api/connectors/<system>/webhook/ — Monday calls us here.

    Unauthenticated by design (it is the vendor's endpoint) but
    idempotent per delivery id, and every delivery is stored verbatim
    for replay. A signature check belongs with the live-credential
    transport; the storage-idempotency layer below it is enforced
    regardless.
    """

    permission_classes = []

    def post(self, request, system):
        connector = ExternalConnector.objects.filter(system=system).first()
        if connector is None:
            return Response({"detail": "Not found."},
                            status=status.HTTP_404_NOT_FOUND)

        delivery_id = (request.headers.get("X-Delivery-Id")
                       or request.data.get("delivery_id") or "")
        if not delivery_id:
            return Response({"detail": "delivery_id is required."},
                            status=status.HTTP_400_BAD_REQUEST)
        result = services.ingest_webhook(
            connector, delivery_id=str(delivery_id),
            event_type=str(request.data.get("event_type", "unknown")),
            payload=request.data)
        return Response(result)
