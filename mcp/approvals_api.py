"""
The human side of the approval queue.

``GET  /api/mcp/approvals/``             — the queue.
``POST /api/mcp/approvals/<id>/decide/`` — approve or reject.

Approval runs the tool **as the agent's principal** — the account the
agent acted for — because that is whose credentials the human reviewed.
Running it as the approver would launder the agent's call through
someone else's permissions. The wrapped handler receives ``approval_id``
so the effect and the human decision are one auditable pair, and the
decision itself is audited with the approver's identity.
"""

import logging

from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from core_platform.audit import AuditEventSeverity, AuditLogger
from core_platform.rbac import Permission, has_permission

from .models import AgentActionApproval
from .registry import _require_params, get_tool

logger = logging.getLogger(__name__)


def _audit(actor, action: str, target_id, *, request, severity, **metadata):
    AuditLogger().log(
        actor=actor,
        action=action,
        target_type="mcp_approval",
        target_id=target_id,
        severity=severity,
        request=request,
        metadata=metadata,
    )


class ApprovalQueueView(APIView):
    """GET /api/mcp/approvals/ — pending agent actions."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not has_permission(request.user, Permission.TENANT_MANAGE):
            return Response({"detail": "Needs tenant.manage."}, status=status.HTTP_403_FORBIDDEN)
        rows = AgentActionApproval.objects.filter(status=AgentActionApproval.Status.PENDING)[:100]
        return Response(
            {
                "results": [
                    {
                        "id": r.id,
                        "tool_name": r.tool_name,
                        "arguments": r.arguments,
                        "requested_by": r.requested_by.get_full_name(),
                        "requested_at": r.created_at,
                    }
                    for r in rows
                ]
            }
        )


class ApprovalDecisionView(APIView):
    """POST /api/mcp/approvals/<id>/decide/ — approve or reject."""

    permission_classes = [IsAuthenticated]

    def post(self, request, approval_id):
        if not has_permission(request.user, Permission.TENANT_MANAGE):
            return Response({"detail": "Needs tenant.manage."}, status=status.HTTP_403_FORBIDDEN)

        decision = str(request.data.get("decision", "")).lower()
        if decision not in ("approve", "reject"):
            return Response(
                {"detail": "decision must be 'approve' or 'reject'."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            row = AgentActionApproval.objects.select_related("requested_by").get(pk=approval_id)
        except AgentActionApproval.DoesNotExist:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)

        if row.status != AgentActionApproval.Status.PENDING:
            return Response(
                {"detail": f"Already decided ({row.status})."}, status=status.HTTP_409_CONFLICT
            )

        tool = get_tool(row.tool_name)
        if tool is None:
            # The tool was unregistered between request and decision; a
            # human must not approve a call that can no longer be made.
            row.status = AgentActionApproval.Status.REJECTED
            row.decided_by = request.user
            row.error = "tool no longer registered"
            row.save(update_fields=["status", "decided_by", "error", "updated_at"])
            _audit(
                request.user,
                "mcp.approval_auto_rejected",
                row.tool_name,
                request=request,
                target_id=row.id,
                severity=AuditEventSeverity.WARNING,
                reason="tool_gone",
            )
            return Response(
                {"id": row.id, "status": "rejected", "reason": "tool no longer registered"}
            )

        # The approver must hold the *tool's* permission, not just the
        # queue's: authorising a certificate run needs certificate.request.
        if not has_permission(request.user, Permission(tool.permission)):
            return Response(
                {"detail": f"Approving this tool needs {tool.permission}."},
                status=status.HTTP_403_FORBIDDEN,
            )

        row.decided_by = request.user
        row.decided_at = timezone.now()

        if decision == "reject":
            row.status = AgentActionApproval.Status.REJECTED
            row.save(update_fields=["status", "decided_by", "decided_at", "updated_at"])
            _audit(
                request.user,
                "mcp.approval_rejected",
                row.tool_name,
                request=request,
                severity=AuditEventSeverity.WARNING,
                approval_id=row.id,
                requested_by=row.requested_by.email,
            )
            return Response({"id": row.id, "status": "rejected"})

        try:
            clean = _require_params(tool, row.arguments)
            result = tool.handler(row.requested_by, **clean)
        except Exception as exc:
            row.status = AgentActionApproval.Status.FAILED
            row.error = str(exc)
            row.save(update_fields=["status", "decided_by", "decided_at", "error", "updated_at"])
            _audit(
                request.user,
                "mcp.approval_executed",
                row.tool_name,
                request=request,
                target_id=row.id,
                severity=AuditEventSeverity.ERROR,
                error=str(exc),
            )
            return Response(
                {"id": row.id, "status": "failed", "error": str(exc)},
                status=status.HTTP_400_BAD_REQUEST,
            )

        row.status = AgentActionApproval.Status.EXECUTED
        row.result = result
        row.save(update_fields=["status", "decided_by", "decided_at", "result", "updated_at"])
        _audit(
            request.user,
            "mcp.approval_approved",
            row.tool_name,
            request=request,
            severity=AuditEventSeverity.WARNING,
            approval_id=row.id,
            requested_by=row.requested_by.email,
        )
        return Response({"id": row.id, "status": "executed", "result": result})
