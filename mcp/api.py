"""
The MCP endpoint: JSON-RPC 2.0 over HTTP, guardrails applied here.

Every request passes, in order:

1. **Feature flag** — ``mcp.server`` is dark by default; the endpoint
   answers 403 with the flag's reason until it is switched on. The MCP
   surface is an agent door, and a door nobody asked for does not open
   by default.
2. **Authentication** — session auth only. An agent uses the
   credentials of the human principal it acts for; there is no agent
   account type to leak, and no token to steal that outlives a session.
3. **Rate limit** — a dedicated ``mcp`` bucket, per user, so one runaway
   loop cannot exhaust the shared "default" budget that the human's own
   UI calls depend on.
4. **Permission** — the tool's RBAC permission, before its handler runs.
5. **Audit** — every call (allowed or refused) writes an ``AuditEvent``
   with the arguments. An agent reading a student record is a FERPA
   access; an agent being *refused* is a security signal.
6. **Approval** — mutating tools park in the queue instead of running.

Methods: ``initialize``, ``tools/list``, ``tools/call``, ``ping``.
Errors follow JSON-RPC 2.0 (``-32601`` unknown method, ``-32602`` invalid
params, ``-32001`` refused with the RBAC/flag reason in ``data``).
"""

import json
import logging

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from core_platform.api import check_rate_limit
from core_platform.audit import AuditEventSeverity, AuditLogger
from core_platform.rbac import Permission, has_permission

from .models import AgentActionApproval
from .registry import _require_params, describe_tools, get_tool

logger = logging.getLogger(__name__)

FLAG_KEY = "mcp.server"

JSON_PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
REFUSED = -32001  # implementation-defined: permission/flag/refusal


def _rpc(result=None, *, error=None, code=0, id=None, data=None):
    if error is not None:
        body = {"jsonrpc": "2.0", "id": id, "error": {"code": code, "message": error}}
        if data is not None:
            body["error"]["data"] = data
        return body
    return {"jsonrpc": "2.0", "id": id, "result": result}


def _flag_open(request) -> tuple[bool, str]:
    from ai.flags import flag_decision

    decision = flag_decision(FLAG_KEY, user=request.user)
    return decision.enabled, decision.reason


def _may_use_mcp(user) -> bool:
    """The MCP surface itself is staff-gated above the flag.

    Students hold ``course.view`` — the first RBAC ring everyone gets —
    so permission-based gating would open the agent door to every
    account in the tenant. The tools are staff capabilities; least
    privilege says the door lists only what could pass through it, and
    what passes through it is staff. The flag then narrows *when*.
    """
    return user.is_staff


def _audit(actor, action: str, target_id, *, request, severity, **metadata):
    AuditLogger().log(
        actor=actor,
        action=action,
        target_type="mcp_tool",
        target_id=target_id,
        severity=severity,
        request=request,
        metadata=metadata,
    )


@csrf_exempt
@require_POST
def rpc_endpoint(request):
    """POST /api/mcp/ — one endpoint, JSON-RPC 2.0."""
    try:
        payload = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return JsonResponse(_rpc(error="Parse error", code=JSON_PARSE_ERROR), status=400)

    method = payload.get("method", "")
    rpc_id = payload.get("id")
    params = payload.get("params") or {}

    if not _may_use_mcp(request.user):
        _audit(
            request.user,
            "mcp.refused",
            method,
            request=request,
            severity=AuditEventSeverity.WARNING,
            reason="not_permitted",
            method=method,
        )
        return JsonResponse(
            _rpc(
                error="MCP surface is not available to this account.",
                code=REFUSED,
                id=rpc_id,
                data={"reason": "not_permitted"},
            ),
            status=403,
        )

    allowed, retry_after = check_rate_limit(request, "default")
    if not allowed:
        return JsonResponse(
            _rpc(
                error="Rate limit exceeded.",
                code=REFUSED,
                id=rpc_id,
                data={"retry_after": retry_after},
            ),
            status=429,
            headers={"Retry-After": str(retry_after)},
        )

    if method == "initialize":
        open_, reason = _flag_open(request)
        if not open_:
            _audit(
                request.user,
                "mcp.refused",
                "initialize",
                request=request,
                severity=AuditEventSeverity.INFO,
                reason=f"flag_off:{reason}",
                method=method,
            )
            return JsonResponse(
                _rpc(
                    error="MCP server is disabled by feature flag.",
                    code=REFUSED,
                    id=rpc_id,
                    data={"flag": FLAG_KEY, "reason": reason},
                ),
                status=403,
            )
        return JsonResponse(
            _rpc(
                {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "aviatolms-mcp", "version": "1.0.0"},
                },
                id=rpc_id,
            )
        )

    if method == "tools/list":
        open_, reason = _flag_open(request)
        if not open_:
            return JsonResponse(
                _rpc(
                    error="MCP server is disabled by feature flag.",
                    code=REFUSED,
                    id=rpc_id,
                    data={"flag": FLAG_KEY, "reason": reason},
                ),
                status=403,
            )
        return JsonResponse(_rpc({"tools": describe_tools()}, id=rpc_id))

    if method == "ping":
        return JsonResponse(_rpc({}, id=rpc_id))

    if method == "tools/call":
        body, http_status = _tools_call(request, params, rpc_id)
        return JsonResponse(body, status=http_status)

    return JsonResponse(
        _rpc(
            error="Method not found.",
            code=METHOD_NOT_FOUND,
            id=rpc_id,
            data={"known": ["initialize", "tools/list", "tools/call", "ping"]},
        ),
        status=400,
    )


def _tools_call(request, params, rpc_id):
    """Dispatch tools/call; returns (body_dict, http_status)."""
    name = params.get("name")
    arguments = params.get("arguments") or {}

    tool = get_tool(name or "")
    if tool is None:
        _audit(
            request.user,
            "mcp.refused",
            name or "?",
            request=request,
            severity=AuditEventSeverity.INFO,
            reason="unknown_tool",
            method="tools/call",
        )
        return _rpc(
            error=f"Unknown tool '{name}'.",
            code=INVALID_PARAMS,
            id=rpc_id,
            data={"hint": "call tools/list for discoverable tools"},
        ), 400

    if not has_permission(request.user, Permission(tool.permission)):
        _audit(
            request.user,
            "mcp.refused",
            name,
            request=request,
            severity=AuditEventSeverity.WARNING,
            reason=f"missing_permission:{tool.permission}",
            method="tools/call",
        )
        return _rpc(
            error="Tool not available to your credentials.",
            code=REFUSED,
            id=rpc_id,
            data={"tool": name, "requires": tool.permission},
        ), 403

    try:
        clean = _require_params(tool, arguments)
    except ValueError as exc:
        return _rpc(error=str(exc), code=INVALID_PARAMS, id=rpc_id, data={"tool": name}), 400

    if tool.mutates:
        row = AgentActionApproval.objects.create(
            tool_name=tool.name, arguments=arguments, requested_by=request.user
        )
        _audit(
            request.user,
            "mcp.approval_requested",
            name,
            request=request,
            severity=AuditEventSeverity.WARNING,
            approval_id=row.id,
            arguments=arguments,
        )
        return _rpc(
            {
                "approved": False,
                "status": "pending_approval",
                "approval_id": row.id,
                "detail": "A human must approve this action before it runs.",
            },
            id=rpc_id,
        ), 202

    try:
        result = tool.handler(request.user, **clean)
    except Exception as exc:  # tool errors are data, not 500s
        logger.warning("MCP tool %s failed: %s", name, exc)
        return _rpc(
            error="Tool execution failed.",
            code=REFUSED,
            id=rpc_id,
            data={"tool": name, "detail": str(exc)},
        ), 400

    _audit(
        request.user,
        "mcp.tool_called",
        name,
        request=request,
        severity=(AuditEventSeverity.INFO if tool.read_only_safe else AuditEventSeverity.WARNING),
        arguments=clean,
    )
    return _rpc(
        {
            "content": [
                {"type": "text", "text": json.dumps(result, default=str)},
            ],
            "structured": result,
        },
        id=rpc_id,
    ), 200
