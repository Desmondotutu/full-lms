"""
Audit-trail API (Unified Upgrade, Sprint 3 — §2.2 security layer).

- GET /api/audit/events/            — filterable audit viewer (AUDIT_VIEW).
- GET /api/audit/events/verify/     — walks the tamper-evident hash chain
  (AUDIT_VIEW); reports linkage + payload integrity.
- GET /api/audit/export/            — SIEM export (JSON lines; AUDIT_EXPORT).

Audit events are append-only: neither endpoint exposes any mutation.
"""

import json

from django.http import HttpResponse
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from communications.models import AuditEvent
from core_platform.audit import (
    AUDIT_HASHED_FIELDS,
    AuditEventSeverity,
    AuditLogger,
    compute_event_hash,
)
from core_platform.rbac import Permission as Perm
from core_platform.rbac import has_permission


def _hash_payload(row: AuditEvent) -> str:
    """Recompute the chained hash from DB-stored fields (shared algorithm
    with AuditLogger.log via core_platform.audit.compute_event_hash)."""
    return compute_event_hash(
        row.previous_hash,
        {name: getattr(row, name) for name in AUDIT_HASHED_FIELDS},
    )


def _event_payload(row: AuditEvent) -> dict:
    return {
        "id": row.id,
        "timestamp": row.created_at,
        "actor_id": row.actor_id,
        "actor_email": row.actor_email,
        "actor_role": row.actor_role,
        "action": row.action,
        "target_type": row.target_type,
        "target_id": row.target_id,
        "severity": row.severity,
        "before_state": row.before_state,
        "after_state": row.after_state,
        "metadata": row.metadata,
        "request_id": row.request_id,
        "ip_address": row.ip_address,
        "event_hash": row.event_hash,
        "previous_hash": row.previous_hash,
    }


AUDIT_FILTER_PARAMS = (
    "action",
    "actor_id",
    "actor_email",
    "severity",
    "target_type",
    "target_id",
    "since",
    "until",
)


def _filtered_events(request):
    qs = AuditEvent.objects.all().order_by("-created_at", "-id")
    params = request.query_params
    if params.get("action"):
        qs = qs.filter(action__iexact=params["action"])
    if params.get("actor_id"):
        qs = qs.filter(actor_id=params["actor_id"])
    if params.get("actor_email"):
        qs = qs.filter(actor_email__icontains=params["actor_email"])
    if params.get("severity"):
        # Suggested-features §1.2 / INCIDENT-RESPONSE-RUNBOOK §3: the
        # admin panel's default triage view is "warning,critical" — accept
        # a comma-separated list (single values keep working).
        severities = [s.strip() for s in params["severity"].split(",") if s.strip()]
        if len(severities) == 1:
            qs = qs.filter(severity=severities[0])
        else:
            qs = qs.filter(severity__in=severities)
    if params.get("target_type"):
        qs = qs.filter(target_type__iexact=params["target_type"])
    if params.get("target_id"):
        qs = qs.filter(target_id=str(params["target_id"]))
    if params.get("since"):
        qs = qs.filter(created_at__gte=params["since"])
    if params.get("until"):
        qs = qs.filter(created_at__lte=params["until"])
    return qs


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def audit_events_view(request):
    """GET /api/audit/events/ — the admin audit-trail viewer.

    Compliance-facing (Sprint 3 deliverable): every data access and mutation
    recorded by AuditLogger, filterable and read-only. Gate: AUDIT_VIEW.
    """
    if not has_permission(request.user, Perm.AUDIT_VIEW):
        return Response(
            {"detail": "You do not have permission to view the audit trail."},
            status=status.HTTP_403_FORBIDDEN,
        )

    PAGE_SIZE = 50
    try:
        page = max(int(request.query_params.get("page", "1")), 1)
    except ValueError:
        page = 1

    qs = _filtered_events(request)
    total = qs.count()
    rows = qs[(page - 1) * PAGE_SIZE : page * PAGE_SIZE]

    return Response(
        {
            "results": [_event_payload(r) for r in rows],
            "total": total,
            "page": page,
            "page_size": PAGE_SIZE,
        }
    )


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def audit_verify_view(request):
    """GET /api/audit/events/verify/ — tamper-evidence check.

    Walks this tenant's chain oldest→newest and verifies:
    1. LINKAGE: every row's previous_hash equals the prior row's event_hash
       (genesis rows carry 'genesis').
    2. PAYLOAD: the stored event_hash matches a recomputation over the
       DB-stored fields (fails if content was edited in place).

    Acceptance criterion (Sprint 3): 'audit entries tamper-evident'.
    """
    if not has_permission(request.user, Perm.AUDIT_VIEW):
        return Response(
            {"detail": "You do not have permission to verify the audit trail."},
            status=status.HTTP_403_FORBIDDEN,
        )

    rows = list(AuditEvent.objects.all().order_by("created_at", "id"))
    broken_link, unverified_payload = [], []
    previous_hash = "genesis"
    for row in rows:
        if (row.previous_hash or "genesis") != previous_hash:
            broken_link.append(row.id)
        if row.event_hash != _hash_payload(row):
            unverified_payload.append(row.id)
        previous_hash = row.event_hash

    valid = not broken_link and not unverified_payload
    AuditLogger().log(
        actor=request.user,
        action="audit.trail_verified",
        target_type="audit_chain",
        target_id="public",
        severity=AuditEventSeverity.INFO if valid else AuditEventSeverity.CRITICAL,
        request=request,
        metadata={
            "checked": len(rows),
            "valid": valid,
            "broken_link": broken_link[:20],
            "unverified_payload": unverified_payload[:20],
        },
    )
    return Response(
        {
            "valid": valid,
            "checked": len(rows),
            "broken_linkage": broken_link,
            "unverified_payload": unverified_payload,
        }
    )


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def audit_export_view(request):
    """GET /api/audit/export/?since=&until=&action= — SIEM export.

    Streams newline-delimited JSON (JSON Lines) for SIEM ingestion
    (Splunk/Chronicle/Elastic each accept NDJSON). Gate: AUDIT_EXPORT.
    Every export is itself audited (FERPA/GDPR discipline).
    """
    if not has_permission(request.user, Perm.AUDIT_EXPORT):
        return Response(
            {"detail": "You do not have permission to export the audit trail."},
            status=status.HTTP_403_FORBIDDEN,
        )

    rows = _filtered_events(request).order_by("created_at", "id")[:10000]
    body = "\n".join(json.dumps(_event_payload(r), default=str) for r in rows)

    AuditLogger().log(
        actor=request.user,
        action="audit.trail_exported",
        target_type="audit_chain",
        target_id="public",
        severity=AuditEventSeverity.WARNING,
        request=request,
        metadata={
            "exported": len(rows),
            "filters": {
                k: request.query_params.get(k)
                for k in AUDIT_FILTER_PARAMS
                if request.query_params.get(k)
            },
        },
    )
    # Raw NDJSON must bypass DRF's JSON renderer (which would re-encode the
    # string); return a plain Django response instead.
    response = HttpResponse(body, content_type="application/x-ndjson; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="audit-export.ndjson"'
    return response
