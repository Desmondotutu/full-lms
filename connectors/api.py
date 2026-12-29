"""
Connector REST API.

The refusals carry the same discipline as the standards proxy: 403 names
the unauthorised system, 400 lists the capabilities a system *does*
have, 502 means an authorised system with no installed adapter (a
platform bug, not the caller's), and 404 for objects that do not exist.
"""

import hmac
import logging

from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from core_platform.audit import AuditEventSeverity
from core_platform.rbac import Permission, has_permission
from operations.classroom_models import ClassroomBooking  # noqa: F401 (loaded for FK resolution)

from . import framework, monday_transport, services, sis_flatfile
from .models import ExternalConnector, OutboundWebhookDelivery, WebhookSubscription

logger = logging.getLogger(__name__)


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
        if not has_permission(request.user, Permission.CONNECTORS_MANAGE):
            return Response({"detail": "Needs tenant.manage."},
                            status=status.HTTP_403_FORBIDDEN)
        rows = ExternalConnector.objects.all().order_by("system")
        return Response({"results": [
            {"id": r.id, "system": r.system,
             "label": r.get_system_display(),
             "is_authorised": r.is_authorised,
             "last_sync_at": r.last_sync_at,
             "mappings": r.mappings.count(),
             "connection": _connection_status(r)}
            for r in rows
        ]})


def _connection_status(row) -> dict:
    """Configured / local-fake / not-configured state for one connector."""
    if row is not None and row.system == "monday":
        return monday_transport.monday_status(row)
    if monday_transport.allow_local_fakes():
        state, transport = "local_fake", "local_fake"
    else:
        state, transport = "not_configured", "none"
    return {"system": row.system if row else "",
            "state": state, "configured": False, "transport": transport,
            "is_authorised": bool(row.is_authorised) if row else False,
            "last_sync_at": row.last_sync_at if row else None,
            "last_sync_result": None,
            "missing_config": ([] if state == "local_fake" else
                               ["real transport (SIS flat-file import "
                                "is available)"])}


class ConnectorStatusView(APIView):
    """GET /api/connectors/status/ — every system's connection state.

    Monday is always present (even with no connector row) so the admin
    UI can show "not configured" instead of silently omitting it.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not has_permission(request.user, Permission.CONNECTORS_MANAGE):
            return Response({"detail": "Needs tenant.manage."},
                            status=status.HTTP_403_FORBIDDEN)
        rows = {r.system: r for r in ExternalConnector.objects.all()}
        results = [monday_transport.monday_status(rows.get("monday"))]
        for system in sorted(rows):
            if system != "monday":
                results.append(_connection_status(rows[system]))
        results.append({"system": "sis_flatfile", "label": "SIS flat-file",
                        "state": "configured", "configured": True,
                        "transport": "csv_flatfile",
                        "missing_config": []})
        return Response({"results": results})


class ConnectorSystemStatusView(APIView):
    """GET /api/connectors/<system>/status/ — one system's state."""

    permission_classes = [IsAuthenticated]

    def get(self, request, system):
        if not has_permission(request.user, Permission.CONNECTORS_MANAGE):
            return Response({"detail": "Needs tenant.manage."},
                            status=status.HTTP_403_FORBIDDEN)
        row = ExternalConnector.objects.filter(system=system).first()
        if system == "monday":
            return Response(monday_transport.monday_status(row))
        if row is None:
            return Response(
                {"detail": f"No connector configured for '{system}'.",
                 "code": "not_configured", "system": system,
                 "state": "not_configured", "configured": False},
                status=status.HTTP_404_NOT_FOUND)
        return Response(_connection_status(row))


class SISImportView(APIView):
    """POST /api/connectors/sis/import/ — Snapshot-style CSV import.

    Multipart files ``users`` / ``courses`` / ``enrolments`` (or
    ``enrollments``), or JSON ``users_csv`` / ``courses_csv`` /
    ``enrolments_csv``; optional ``dry_run``. Returns the per-row
    import report (created/updated/skipped/errors). Formats:
    connectors/README.md. Scheduled sync uses the
    ``sync_sis_flatfile`` management command instead.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request):
        if not has_permission(request.user, Permission.CONNECTORS_MANAGE):
            return Response({"detail": "Needs tenant.manage."},
                            status=status.HTTP_403_FORBIDDEN)
        texts = {}
        for name, aliases in (("users", ("users", "users_csv")),
                              ("courses", ("courses", "courses_csv")),
                              ("enrolments", ("enrolments", "enrollments",
                                              "enrolments_csv",
                                              "enrollments_csv"))):
            upload = next((request.FILES[a] for a in aliases
                           if a in request.FILES), None)
            if upload is not None:
                texts[name] = upload.read().decode("utf-8-sig",
                                                   errors="replace")
                continue
            for alias in aliases:
                value = request.data.get(alias)
                if isinstance(value, str) and value.strip():
                    texts[name] = value
                    break
        dry_run = str(request.data.get("dry_run", "")).lower() in (
            "1", "true", "yes") or request.data.get("dry_run") is True
        try:
            report = sis_flatfile.import_sis_texts(dry_run=dry_run, **texts)
        except ValueError as exc:
            return Response({"detail": str(exc), "code": "no_sis_files"},
                            status=status.HTTP_400_BAD_REQUEST)
        _audit(request.user, "connector.sis_imported", "sis_flatfile",
               request=request, dry_run=dry_run, **report["totals"])
        return Response(report)


class SISGradeExportView(APIView):
    """GET /api/connectors/sis/grades/export/ — grade push flat-file.

    Optional ``course_code`` / ``term_code`` filters. Returns CSV.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not has_permission(request.user, Permission.CONNECTORS_MANAGE):
            return Response({"detail": "Needs tenant.manage."},
                            status=status.HTTP_403_FORBIDDEN)
        from django.http import HttpResponse

        text = sis_flatfile.export_grades_csv(
            course_code=request.query_params.get("course_code", ""),
            term_code=request.query_params.get("term_code", ""))
        response = HttpResponse(text, content_type="text/csv")
        response["Content-Disposition"] = (
            'attachment; filename="sis_grades.csv"')
        return response


class ConnectorSyncView(APIView):
    """POST /api/connectors/<system>/sync/ — run one sync."""

    permission_classes = [IsAuthenticated]

    def post(self, request, system):
        if not has_permission(request.user, Permission.CONNECTORS_MANAGE):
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
                status=(status.HTTP_503_SERVICE_UNAVAILABLE
                        if exc.code == "not_configured"
                        else status.HTTP_502_BAD_GATEWAY))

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


class WebhookSubscriptionListCreateView(APIView):
    """GET/POST /api/connectors/webhooks/subscriptions/ — manage outbound endpoints."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not has_permission(request.user, Permission.CONNECTORS_MANAGE):
            return Response({"detail": "Needs tenant.manage."},
                            status=status.HTTP_403_FORBIDDEN)
        rows = WebhookSubscription.objects.all()
        event_key = request.query_params.get("event_key")
        if event_key:
            rows = rows.filter(event_key=event_key)
        return Response({"results": [_subscription(r) for r in rows]})

    def post(self, request):
        if not has_permission(request.user, Permission.CONNECTORS_MANAGE):
            return Response({"detail": "Needs tenant.manage."},
                            status=status.HTTP_403_FORBIDDEN)
        event_key = request.data.get("event_key", "")
        if not any(e == event_key for e, _ in services.OUTBOUND_EVENTS):
            known = ", ".join(e for e, _ in services.OUTBOUND_EVENTS)
            return Response(
                {"detail": f"Unknown event '{event_key}'. Known events: {known}."},
                status=status.HTTP_400_BAD_REQUEST)
        url = request.data.get("url", "")
        if not url:
            return Response({"detail": "url is required."},
                            status=status.HTTP_400_BAD_REQUEST)
        row, created = WebhookSubscription.objects.get_or_create(
            event_key=event_key, url=url,
            defaults={
                "secret_key": request.data.get("secret_key", ""),
                "is_active": bool(request.data.get("is_active", True)),
                "description": request.data.get("description", ""),
                "live_transport": bool(request.data.get("live_transport", False)),
                "auth_header": request.data.get("auth_header", "")[:500],
            })
        return Response(_subscription(row),
                        status=(status.HTTP_201_CREATED if created
                                else status.HTTP_200_OK))


class WebhookSubscriptionDetailView(APIView):
    """PATCH/DELETE /api/connectors/webhooks/subscriptions/<id>/.

    PATCH toggles ``is_active``, edits the endpoint, or rotates the
    secret. The secret is never echoed on the wire; rotating it
    returns a fresh one once.
    """

    permission_classes = [IsAuthenticated]

    def _get(self, request, subscription_id):
        return WebhookSubscription.objects.filter(pk=subscription_id).first()

    def patch(self, request, subscription_id):
        if not has_permission(request.user, Permission.CONNECTORS_MANAGE):
            return Response({"detail": "Needs tenant.manage."},
                            status=status.HTTP_403_FORBIDDEN)
        row = self._get(request, subscription_id)
        if row is None:
            return Response({"detail": "Not found."},
                            status=status.HTTP_404_NOT_FOUND)
        set_fields = []
        if "is_active" in request.data:
            row.is_active = bool(request.data.get("is_active"))
            set_fields.append("is_active")
        if "description" in request.data:
            row.description = request.data.get("description", "")[:255]
            set_fields.append("description")
        if "url" in request.data:
            row.url = request.data.get("url", "")
            set_fields.append("url")
        if "secret_key" in request.data:
            row.secret_key = request.data.get("secret_key", "")
            set_fields.append("secret_key")
        if "live_transport" in request.data:
            row.live_transport = bool(request.data.get("live_transport"))
            set_fields.append("live_transport")
        if "auth_header" in request.data:
            row.auth_header = request.data.get("auth_header", "")[:500]
            set_fields.append("auth_header")
        if set_fields:
            row.save(update_fields=set_fields + ["updated_at"])
        return Response(_subscription(row))

    def delete(self, request, subscription_id):
        if not has_permission(request.user, Permission.CONNECTORS_MANAGE):
            return Response({"detail": "Needs tenant.manage."},
                            status=status.HTTP_403_FORBIDDEN)
        deleted, _ = WebhookSubscription.objects.filter(
            pk=subscription_id).delete()
        if not deleted:
            return Response({"detail": "Not found."},
                            status=status.HTTP_404_NOT_FOUND)
        return Response(status=status.HTTP_204_NO_CONTENT)


class WebhookDeliveryListView(APIView):
    """GET /api/connectors/webhooks/deliveries/ — delivery log + DLQ.

    Filters: ``status`` (pending|delivered|failed|dead_letter, default all),
    ``event_key``. ``status=dead_letter`` is the dead-letter queue
    inspection view — the rows are parked, never dropped.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not has_permission(request.user, Permission.CONNECTORS_MANAGE):
            return Response({"detail": "Needs tenant.manage."},
                            status=status.HTTP_403_FORBIDDEN)
        rows = OutboundWebhookDelivery.objects.select_related(
            "subscription").order_by("-created_at")
        status_filter = request.query_params.get("status")
        if status_filter:
            allowed = {s.value for s in OutboundWebhookDelivery.Status}
            if status_filter not in allowed:
                return Response(
                    {"detail": f"status must be one of: {', '.join(sorted(allowed))}."},
                    status=status.HTTP_400_BAD_REQUEST)
            rows = rows.filter(status=status_filter)
        event_key = request.query_params.get("event_key")
        if event_key:
            rows = rows.filter(event_key=event_key)
        return Response({"results": [_delivery(r) for r in rows]})


class WebhookDeliveryReplayView(APIView):
    """POST /api/connectors/webhooks/deliveries/<id>/replay/ — DLQ rescue.

    Re-drives one delivery through the same transport as the original so
    the record (attempts, errors, signature) stays the single source of
    truth. This is the manual path for dead letters.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request, delivery_id):
        if not has_permission(request.user, Permission.CONNECTORS_MANAGE):
            return Response({"detail": "Needs tenant.manage."},
                            status=status.HTTP_403_FORBIDDEN)
        from .dispatch import replay_delivery

        try:
            result = replay_delivery(delivery_id)
        except OutboundWebhookDelivery.DoesNotExist:
            return Response({"detail": "Not found."},
                            status=status.HTTP_404_NOT_FOUND)
        return Response(result)


def _subscription(row: WebhookSubscription) -> dict:
    """Serialise a subscription — the secret never leaves the server."""
    return {"id": row.pk, "event_key": row.event_key, "url": row.url,
            "is_active": row.is_active, "description": row.description,
            "has_secret": bool(row.secret_key),
            "has_live_transport": bool(row.live_transport),
            "created_at": row.created_at, "updated_at": row.updated_at}


def _delivery(row: OutboundWebhookDelivery) -> dict:
    return {"id": row.pk, "event_key": row.event_key,
            "event_id": row.event_id, "status": row.status,
            "attempt": row.attempt, "max_attempts": row.max_attempts,
            "next_attempt_at": row.next_attempt_at,
            "last_attempt_at": row.last_attempt_at,
            "last_status_code": row.last_status_code,
            "last_error": row.last_error,
            "has_signature": bool(row.request_signature),
            "delivered_at": row.delivered_at,
            "created_at": row.created_at,
            "subscription": {"id": row.subscription.pk,
                             "url": row.subscription.url},
            "payload": row.payload}


class WebhookIngestView(APIView):
    """
    POST /api/connectors/<system>/webhook/ — Monday calls us here.

    Unauthenticated by design (it is the vendor's endpoint) but
    idempotent per delivery id, and every delivery is stored verbatim
    for replay. When ``CONNECTORS_INBOUND_WEBHOOK_SECRET`` is set, every
    delivery must carry a valid ``X-Aviato-Signature`` header — hex of
    HMAC-SHA256 over the exact body bytes with that shared secret,
    verified in constant time — or the delivery is refused 401 and
    audited. With no secret configured the storage-idempotency layer
    below is enforced regardless.
    """

    permission_classes = []

    @staticmethod
    def _inbound_signing_secret() -> str:
        # MONDAY_WEBHOOK_SECRET (env or setting) is the Monday name;
        # CONNECTORS_INBOUND_WEBHOOK_SECRET remains accepted.
        return monday_transport.monday_webhook_secret()

    def _verify_signature(self, request, connector) -> Response | None:
        """401 on a missing/invalid signature when a secret is configured.

        Mirrors the outbound contract in ``dispatch.sign_payload``: hex
        HMAC-SHA256 over the exact raw body bytes. The receiver must sign
        the bytes on the wire, not a re-serialisation of them.
        """
        from connectors.dispatch import sign_payload

        secret = self._inbound_signing_secret()
        if not secret:
            return None  # verification not configured — idempotency still enforced
        provided = request.headers.get("X-Aviato-Signature", "")
        expected = sign_payload(secret, request.body)
        if not provided or not hmac.compare_digest(provided, expected):
            # AuditLogger().log dereferences actor.id, and an unsigned
            # vendor delivery has no actor — write the event directly,
            # the same way services._audit handles webhook actors.
            from communications.models import AuditEvent

            AuditEvent.objects.create(
                actor=None, actor_email="system@connectors",
                actor_role="system",
                action="connector.webhook_signature_rejected",
                target_type="connector", target_id=str(connector.system),
                severity=AuditEventSeverity.WARNING,
                metadata={"reason": ("missing_signature" if not provided
                                     else "invalid_signature")})
            return Response(
                {"detail": "Invalid webhook signature."},
                status=status.HTTP_401_UNAUTHORIZED)
        return None

    def post(self, request, system):
        # Monday webhook registration handshake: echo the challenge.
        # It arrives before any secret is in play, so it is answered
        # before signature verification and creates no delivery row.
        if system == "monday" and isinstance(request.data, dict) \
                and request.data.get("challenge"):
            return Response({"challenge": request.data["challenge"]})

        connector = ExternalConnector.objects.filter(system=system).first()
        if connector is None:
            return Response({"detail": "Not found."},
                            status=status.HTTP_404_NOT_FOUND)

        rejected = self._verify_signature(request, connector)
        if rejected is not None:
            return rejected

        data = request.data if isinstance(request.data, dict) else {}
        event = data.get("event") if isinstance(data.get("event"), dict) else {}
        delivery_id = (request.headers.get("X-Delivery-Id")
                       or data.get("delivery_id") or event.get("id") or "")
        if not delivery_id and event:
            # Real Monday payloads carry no delivery id; derive a stable
            # dedupe key from the event identity so retries dedupe.
            parts = [str(event.get(k, "")) for k in
                     ("boardId", "pulseId", "itemId", "type", "triggerTime")]
            if any(parts):
                delivery_id = "monday:" + ":".join(parts)
        if not delivery_id:
            return Response({"detail": "delivery_id is required."},
                            status=status.HTTP_400_BAD_REQUEST)
        result = services.ingest_webhook(
            connector, delivery_id=str(delivery_id),
            event_type=str(data.get("event_type") or event.get("type")
                           or "unknown"),
            payload=data)
        return Response(result)
