"""Security incident API (T-ISO-02)."""

from django.shortcuts import get_object_or_404
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from aviation.models import SecurityIncident
from aviation.services.security_incidents import (
    create_incident,
    transition_incident,
)
from core_platform.rbac import Permission, require_perm


class SecurityIncidentViewSet(viewsets.ViewSet):
    @require_perm(Permission.AUDIT_EXPORT)
    def list(self, request):
        qs = SecurityIncident.objects.all().order_by("-detected_at")
        data = [
            {
                "id": i.id,
                "reference": i.reference,
                "title": i.title,
                "severity": i.severity,
                "stage": i.stage,
                "detected_at": i.detected_at.isoformat() if i.detected_at else None,
                "contained_at": i.contained_at.isoformat() if i.contained_at else None,
                "notified_at": i.notified_at.isoformat() if i.notified_at else None,
                "closed_at": i.closed_at.isoformat() if i.closed_at else None,
                "corrective_action_id": i.corrective_action_id,
            }
            for i in qs
        ]
        return Response(data)

    @require_perm(Permission.AUDIT_EXPORT)
    def retrieve(self, request, pk=None):
        incident = get_object_or_404(SecurityIncident, pk=pk)
        return Response(
            {
                "id": incident.id,
                "reference": incident.reference,
                "title": incident.title,
                "description": incident.description,
                "severity": incident.severity,
                "stage": incident.stage,
                "detected_at": incident.detected_at.isoformat() if incident.detected_at else None,
                "contained_at": incident.contained_at.isoformat()
                if incident.contained_at
                else None,
                "notified_at": incident.notified_at.isoformat() if incident.notified_at else None,
                "closed_at": incident.closed_at.isoformat() if incident.closed_at else None,
                "corrective_action_id": incident.corrective_action_id,
            }
        )

    @action(detail=False, methods=["post"])
    @require_perm(Permission.AUDIT_EXPORT)
    def create_incident(self, request):
        title = request.data.get("title")
        if not title:
            return Response({"detail": "title is required."}, status=status.HTTP_400_BAD_REQUEST)
        incident = create_incident(
            actor=request.user,
            title=title,
            description=request.data.get("description", ""),
            severity=request.data.get("severity", "medium"),
            open_capa=request.data.get("open_capa", True),
        )
        return Response(
            {"id": incident.id, "reference": incident.reference}, status=status.HTTP_201_CREATED
        )

    @action(detail=True, methods=["post"])
    @require_perm(Permission.AUDIT_EXPORT)
    def transition(self, request, pk=None):
        incident = get_object_or_404(SecurityIncident, pk=pk)
        new_stage = request.data.get("stage")
        if not new_stage:
            return Response({"detail": "stage is required."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            incident = transition_incident(
                incident=incident,
                actor=request.user,
                new_stage=new_stage,
                notify_authority=request.data.get("notify_authority", False),
            )
        except Exception as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response({"id": incident.id, "stage": incident.stage})
