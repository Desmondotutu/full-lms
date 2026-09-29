"""
GDPR/FERPA endpoints: consent management, data export (DSAR access) and
erasure requests with an admin approval workflow.

Flow:
- POST /api/privacy/requests/ {request_type, reason} — the subject files a
  request. Erasure requests sit in "pending" until an administrator
  approves (erasure is irreversible; FERPA also allows institutions to
  decline when records must be retained).
- POST /api/privacy/requests/{id}/review/ {action: approve|reject, note} —
  admin decision (TENANT_MANAGE_USERS). Approval runs the export or the
  anonymization immediately.
- Consents are upserted per purpose; a grant/revocation is audited.
"""
from django.utils import timezone

from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from core_platform.api import rate_limit
from core_platform.audit import AuditLogger, AuditEventSeverity, AuditEventAction
from core_platform.rbac import has_permission, Permission as Perm

from accounts.models.privacy import ConsentRecord, PrivacyRequest
from accounts.services import privacy_service


def _log(request, user, action: str, severity: str = AuditEventSeverity.INFO, **meta) -> None:
    AuditLogger().log(
        actor=user,
        action=action,
        target_type="privacy_request" if isinstance(user, PrivacyRequest) else "user",
        target_id=getattr(user, "id", None),
        severity=severity,
        request=request,
        metadata=meta or None,
    )


CONSENT_PURPOSES = {value for value, _ in ConsentRecord.PURPOSES}
REQUEST_TYPES = {value for value, _ in PrivacyRequest.REQUEST_TYPES}


def _request_payload(req: PrivacyRequest, *, include_user: bool = False) -> dict:
    data = {
        "id": req.id,
        "request_type": req.request_type,
        "status": req.status,
        "reason": req.reason,
        "created_at": req.created_at,
        "reviewed_at": req.reviewed_at,
        "review_note": req.review_note,
        "completed_at": req.completed_at,
        "result_available": bool(req.result_path),
    }
    if include_user:
        data["user"] = {
            "id": req.user_id,
            "email": req.user.email,
            "name": req.user.get_full_name() or req.user.email,
        }
    return data


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def privacy_overview_view(request):
    """GET /api/privacy/overview/ — the subject's consents + request history."""
    consents = {c.purpose: c.granted for c in ConsentRecord.objects.filter(user=request.user)}
    requests = [_request_payload(r) for r in PrivacyRequest.objects.filter(user=request.user)[:20]]
    return Response({
        "purposes": [
            {"purpose": value, "label": label, "granted": consents.get(value, False)}
            for value, label in ConsentRecord.PURPOSES
        ],
        "requests": requests,
    })


@api_view(["POST"])
@permission_classes([IsAuthenticated])
@rate_limit("default")
def consent_update_view(request):
    """POST /api/privacy/consents/ {purpose, granted} — upsert one consent."""
    purpose = request.data.get("purpose")
    granted = bool(request.data.get("granted"))
    if purpose not in CONSENT_PURPOSES:
        return Response(
            {"purpose": [f"Unknown purpose. Valid: {', '.join(sorted(CONSENT_PURPOSES))}."]},
            status=status.HTTP_400_BAD_REQUEST,
        )

    record, created = ConsentRecord.objects.get_or_create(
        user=request.user, purpose=purpose,
        defaults={"granted": granted, "source": "web",
                  "granted_at": timezone.now() if granted else None},
    )
    if not created:
        record.granted = granted
        record.source = "web"
        record.granted_at = timezone.now() if granted else record.granted_at
        record.revoked_at = timezone.now() if not granted else None
        record.save(update_fields=["granted", "source", "granted_at", "revoked_at"])

    _log(request, request.user, AuditEventAction.CONSENT_CHANGED,
         purpose=purpose, granted=granted)
    return Response({
        "purpose": purpose, "granted": granted,
        "detail": "Preference saved." if created or not granted else "Consent recorded.",
    })


@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
def privacy_requests_view(request):
    """GET  /api/privacy/requests/ — own requests (admins see all).
    POST /api/privacy/requests/ {request_type, reason} — file a request.
    """
    is_admin = has_permission(request.user, Perm.TENANT_MANAGE_USERS)

    if request.method == "GET":
        qs = PrivacyRequest.objects.all() if is_admin else \
            PrivacyRequest.objects.filter(user=request.user)
        return Response([_request_payload(r, include_user=is_admin) for r in qs[:50]])

    # POST — file a request
    request_type = request.data.get("request_type")
    if request_type not in REQUEST_TYPES:
        return Response(
            {"request_type": [f"Unknown type. Valid: {', '.join(sorted(REQUEST_TYPES))}."]},
            status=status.HTTP_400_BAD_REQUEST,
        )

    open_request = PrivacyRequest.objects.filter(
        user=request.user, request_type=request_type,
        status__in=["pending", "in_progress"],
    ).first()
    if open_request:
        return Response(
            {"detail": "You already have an open request of this type."},
            status=status.HTTP_409_CONFLICT,
        )

    privacy_request = PrivacyRequest.objects.create(
        user=request.user,
        request_type=request_type,
        reason=(request.data.get("reason") or "")[:2000],
    )
    if request_type == "erasure":
        _log(request, request.user, AuditEventAction.PRIVACY_ERASURE_REQUESTED,
             request_id=privacy_request.id)
    return Response(_request_payload(privacy_request), status=status.HTTP_201_CREATED)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def privacy_request_cancel_view(request, request_id: int):
    """POST /api/privacy/requests/{id}/cancel/ — the subject cancels their pending request."""
    privacy_request = PrivacyRequest.objects.filter(
        id=request_id, user=request.user).first()
    if not privacy_request:
        return Response({"detail": "Request not found."}, status=status.HTTP_404_NOT_FOUND)
    if privacy_request.status not in ("pending", "in_progress"):
        return Response({"detail": "Only open requests can be cancelled."},
                        status=status.HTTP_400_BAD_REQUEST)
    privacy_request.status = "cancelled"
    privacy_request.save(update_fields=["status", "updated_at"])
    return Response(_request_payload(privacy_request))


@api_view(["POST"])
@permission_classes([IsAuthenticated])
@rate_limit("default")
def privacy_request_review_view(request, request_id: int):
    """POST /api/privacy/requests/{id}/review/ {action: approve|reject, note}.

    Admin-only (TENANT_MANAGE_USERS). Approval executes the request:
    export → file written + completed; erasure → anonymization + logout.
    """
    if not has_permission(request.user, Perm.TENANT_MANAGE_USERS):
        return Response({"detail": "You do not have permission to review privacy requests."},
                        status=status.HTTP_403_FORBIDDEN)

    privacy_request = PrivacyRequest.objects.select_related("user").filter(
        id=request_id).first()
    if not privacy_request:
        return Response({"detail": "Request not found."}, status=status.HTTP_404_NOT_FOUND)
    if privacy_request.status not in ("pending", "in_progress"):
        return Response({"detail": "This request has already been reviewed."},
                        status=status.HTTP_400_BAD_REQUEST)

    action = request.data.get("action")
    note = (request.data.get("note") or "")[:2000]
    if action not in ("approve", "reject"):
        return Response({"action": ["Must be 'approve' or 'reject'."]},
                        status=status.HTTP_400_BAD_REQUEST)

    privacy_request.reviewed_by = request.user
    privacy_request.review_note = note
    privacy_request.reviewed_at = timezone.now()

    if action == "reject":
        privacy_request.status = "rejected"
        privacy_request.save()
        _log(request, request.user, AuditEventAction.PRIVACY_REQUEST_REVIEWED,
             request_id=privacy_request.id, decision="rejected",
             subject=privacy_request.user.email)
        return Response(_request_payload(privacy_request, include_user=True))

    # ── Approved ──
    privacy_request.status = "in_progress"
    privacy_request.save(update_fields=["status", "reviewed_by", "review_note",
                                        "reviewed_at", "updated_at"])
    subject = privacy_request.user

    if privacy_request.request_type == "export":
        try:
            path, summary = privacy_service.export_subject_data(subject)
        except Exception:
            privacy_request.status = "pending"  # retryable
            privacy_request.save(update_fields=["status", "updated_at"])
            raise
        privacy_request.status = "completed"
        privacy_request.result_path = path
        privacy_request.completed_at = timezone.now()
        privacy_request.save()
        _log(request, subject, AuditEventAction.PRIVACY_EXPORT_COMPLETED,
             request_id=privacy_request.id, **{k: v for k, v in summary.items() if k != "bytes"})
        return Response(
            {**_request_payload(privacy_request, include_user=True), "summary": summary})

    # Erasure: audit BEFORE the identity disappears (rows keep actor FK).
    _log(request, subject, AuditEventAction.PRIVACY_ERASURE_COMPLETED,
         request_id=privacy_request.id, approved_by=request.user.email)
    summary = privacy_service.anonymize_user(subject)
    privacy_request.status = "completed"
    privacy_request.completed_at = timezone.now()
    privacy_request.save()
    return Response({**_request_payload(privacy_request, include_user=True),
                     "summary": summary})
