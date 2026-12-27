"""
Append-only audit event service with tamper evidence.

Design:
- Audit events are stored in a dedicated model within each tenant schema.
- Events are append-only — no updates or deletes allowed at the application level.
- Each event includes a chained hash of the previous event for tamper detection.
- Events are queryable by tenant, time range, actor, action, and target.
- Controlled corrections: instead of editing, a new CORRECTION event is appended
  that references the original event.
"""
from __future__ import annotations

import hashlib
import json
import logging
import zlib
from datetime import datetime, timezone
from typing import Any, Optional

logger = logging.getLogger(__name__)


class AuditEventSeverity:
    """Severity levels for audit events."""

    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"


class AuditEventAction:
    """Canonical action types for audit events."""

    # User lifecycle
    USER_CREATED = "user.created"
    USER_INVITED = "user.invited"
    USER_DEACTIVATED = "user.deactivated"
    USER_REACTIVATED = "user.reactivated"
    USER_ROLE_CHANGED = "user.role_changed"
    USER_DELETED = "user.deleted"
    USER_BULK_IMPORTED = "user.bulk_imported"

    # FERPA education-record access logging
    USER_RECORD_ACCESSED = "user.record_accessed"
    DIRECTORY_ACCESSED = "directory.accessed"
    EDUCATION_RECORD_EXPORTED = "education_record.exported"
    # Burst alert (FERPA breach prevention — ferpa_guard)
    EDUCATION_RECORD_BURST = "education_record.burst_alert"

    # Authentication
    LOGIN_SUCCESS = "auth.login_success"
    LOGIN_FAILURE = "auth.login_failure"
    LOGOUT = "auth.logout"
    LOGIN_AS = "auth.login_as"
    LOGIN_AS_EXIT = "auth.login_as_exit"
    LOGIN_LOCKED = "auth.lockout"
    PASSWORD_RESET = "auth.password_reset"
    MFA_ENROLLED = "auth.mfa_enrolled"
    MFA_VERIFIED = "auth.mfa_verified"

    # Single sign-on
    SSO_LOGIN_SUCCESS = "auth.sso_login_success"
    SSO_LOGIN_FAILURE = "auth.sso_login_failure"
    SSO_CONFIGURED = "tenant.sso_configured"

    # Privacy / GDPR-FERPA
    PRIVACY_EXPORT_COMPLETED = "privacy.export_completed"
    PRIVACY_ERASURE_REQUESTED = "privacy.erasure_requested"
    PRIVACY_ERASURE_COMPLETED = "privacy.erasure_completed"
    PRIVACY_REQUEST_REVIEWED = "privacy.request_reviewed"
    CONSENT_CHANGED = "privacy.consent_changed"
    RETENTION_APPLIED = "privacy.retention_applied"

    # Tenant lifecycle
    TENANT_CREATED = "tenant.created"
    TENANT_SUSPENDED = "tenant.suspended"
    TENANT_REACTIVATED = "tenant.reactivated"
    TENANT_DELETED = "tenant.deleted"

    # Platform settings (ADMIN-TAB-UI-SPEC §4.2 — every mutation audited)
    SETTINGS_BRAND_UPDATED = "settings.brand_updated"
    SETTINGS_QUOTAS_UPDATED = "settings.quotas_updated"
    SETTINGS_SYSTEM_UPDATED = "settings.system_updated"
    USER_BATCH_DELETED = "user.batch_deleted"
    COURSE_BATCH_IMPORTED = "course.batch_imported"

    # Course (Phase 2)
    COURSE_CREATED = "course.created"
    COURSE_UPDATED = "course.updated"
    COURSE_DELETED = "course.deleted"
    COURSE_PUBLISHED = "course.published"

    # Enrollment (Phase 2)
    ENROLLMENT_CREATED = "enrollment.created"
    ENROLLMENT_DROPPED = "enrollment.dropped"

    # Assessment (Phase 3)
    ASSESSMENT_CREATED = "assessment.created"
    ASSESSMENT_GRADED = "assessment.graded"
    GRADE_CHANGED = "grade.changed"

    # File operations
    FILE_UPLOADED = "file.uploaded"
    FILE_DOWNLOADED = "file.downloaded"
    FILE_DELETED = "file.deleted"

    # Phase 4 Sprint 19: conversation & collaboration fabric.
    # Additive only — no existing action is renamed, so historical audit rows
    # and any SIEM rule matching on action strings keep working.
    CONVERSATION_CREATED = "conversation.created"
    POST_CREATED = "conversation.post_created"
    POST_DELETED = "conversation.post_deleted"
    WIKI_REVISION_SAVED = "conversation.wiki_revision_saved"
    NOTIFICATION_PREFERENCE_UPDATED = "notification.preference_updated"
    PUSH_DEVICE_REGISTERED = "push.device_registered"

    # Controlled corrections
    CORRECTION = "audit.correction"

    # Instructor language-pack control (§15.1 gap #1) — request/decide trail.
    LANGUAGE_PACK_REQUESTED = "language_pack.requested"
    LANGUAGE_PACK_APPROVED = "language_pack.approved"
    LANGUAGE_PACK_REJECTED = "language_pack.rejected"

    # Zero-trust pipeline (Sprint 3)
    SECURITY_ACCESS_DENIED = "security.access_denied"


def hash_event(previous_hash: str, event_data: dict) -> str:
    """
    Compute a chained SHA-256 hash for tamper evidence.

    Args:
        previous_hash: The hash of the previous event in the chain (or genesis hash).
        event_data: The serializable event payload.

    Returns:
        Hex-encoded SHA-256 digest.
    """
    payload = json.dumps(event_data, sort_keys=True, default=str)
    return hashlib.sha256(f"{previous_hash}:{payload}".encode()).hexdigest()


# Fields hashed into event_hash. Deliberately deterministic and DB-stored
# only (NO wall-clock timestamp), so the verifier in
# communications.api.audit_views can recompute the exact hash from the row
# and detect in-place tampering. Changing this tuple invalidates existing
# chains — treat as a security-relevant migration.
AUDIT_HASHED_FIELDS = (
    "actor_id", "actor_email", "actor_role", "action", "target_type",
    "target_id", "severity", "before_state", "after_state", "metadata",
    "request_id", "ip_address", "previous_hash",
)


def compute_event_hash(previous_hash: str, fields: dict) -> str:
    """Chained event hash over AUDIT_HASHED_FIELDS (writer + verifier agree).

    Normalization note: an empty ``ip_address`` round-trips through the DB as
    NULL (Django's IP-field prep maps '' -> None), so both sides normalize
    None -> '' before hashing.
    """
    payload_fields = {name: fields.get(name) for name in AUDIT_HASHED_FIELDS}
    if payload_fields.get("ip_address") is None:
        payload_fields["ip_address"] = ""
    payload = json.dumps(payload_fields, sort_keys=True, default=str)
    return hashlib.sha256(f"{previous_hash}:{payload}".encode()).hexdigest()


def build_audit_event(
    *,
    actor_id: int,
    actor_email: str,
    actor_role: str,
    action: str,
    target_type: str,
    target_id: str,
    tenant_schema: str,
    severity: str = AuditEventSeverity.INFO,
    before_state: Optional[dict] = None,
    after_state: Optional[dict] = None,
    metadata: Optional[dict] = None,
    request_id: Optional[str] = None,
    ip_address: Optional[str] = None,
) -> dict:
    """
    Build a structured audit event payload ready for storage.

    This returns a dict — the caller is responsible for persisting it
    (via the AuditLog model or equivalent).

    Args:
        actor_id: ID of the user who performed the action.
        actor_email: Email of the actor (denormalized for query convenience).
        actor_role: Role of the actor at the time of the action.
        action: One of AuditEventAction values.
        target_type: The type of resource affected (e.g., 'user', 'course').
        target_id: The ID of the resource affected.
        tenant_schema: The tenant schema where the event occurred.
        severity: AuditEventSeverity level.
        before_state: Snapshot of the resource before the change.
        after_state: Snapshot of the resource after the change.
        metadata: Any additional context.
        request_id: Correlation ID from the HTTP request (if applicable).
        ip_address: Client IP address.

    Returns:
        Dict representing the audit event.
    """
    now = datetime.now(timezone.utc)
    return {
        "timestamp": now.isoformat(),
        "actor_id": actor_id,
        "actor_email": actor_email,
        "actor_role": actor_role,
        "action": action,
        "target_type": target_type,
        "target_id": str(target_id),
        "tenant_schema": tenant_schema,
        "severity": severity,
        "before_state": before_state or {},
        "after_state": after_state or {},
        "metadata": metadata or {},
        "request_id": request_id or "",
        "ip_address": ip_address or "",
    }


class AuditLogger:
    """
    Service class for writing audit events.

    Usage:
        audit = AuditLogger()
        audit.log(
            actor=request.user,
            action=AuditEventAction.COURSE_CREATED,
            target_type="course",
            target_id=course.id,
            after_state={"title": course.title, "code": course.code},
            request=request,
        )
    """

    def __init__(self):
        self._last_event_hash: Optional[str] = None

    def log(
        self,
        *,
        actor: Any,
        action: str,
        target_type: str,
        target_id: Any,
        severity: str = AuditEventSeverity.INFO,
        before_state: Optional[dict] = None,
        after_state: Optional[dict] = None,
        metadata: Optional[dict] = None,
        request: Any = None,
    ) -> dict:
        """
        Write an audit event.

        Args:
            actor: The CustomUser performing the action.
            action: One of AuditEventAction values.
            target_type: Resource type (e.g., 'user', 'course').
            target_id: Resource identifier.
            severity: AuditEventSeverity level.
            before_state: Resource state before the change.
            after_state: Resource state after the change.
            metadata: Additional context.
            request: Django HTTP request (used to extract request_id and IP).

        Returns:
            The built event dict (also logged).
        """
        request_id = None
        ip_address = None
        if request:
            request_id = getattr(request, "correlation_id", None)
            ip_address = request.META.get("REMOTE_ADDR")

        event = build_audit_event(
            actor_id=actor.id,
            actor_email=actor.email or "",
            actor_role=actor.role,
            action=action,
            target_type=target_type,
            target_id=str(target_id),
            # Single-app switch: the schema label is always 'public'. It is
            # kept in the payload because the tamper-evident hash chain salts
            # with it — historical rows carry their original label.
            tenant_schema="public",
            severity=severity,
            before_state=before_state,
            after_state=after_state,
            metadata=metadata,
            request_id=request_id,
            ip_address=ip_address,
        )

        logger.info(
            "AUDIT | %s | %s | %s/%s | by %s (%s)",
            event["tenant_schema"],
            event["action"],
            event["target_type"],
            event["target_id"],
            event["actor_email"],
            event["actor_role"],
        )

        # Persist to DB with tamper-evident chained hash
        try:
            from django.db import connection, transaction

            from communications.models import AuditEvent as AuditEventModel

            # The read-then-insert below is a race: two concurrent writers
            # (e.g. parallel 403 responses hitting ZeroTrustAuditMiddleware)
            # would both read the same "last" hash, so the second row's
            # previous_hash would not match the first row's event_hash and
            # chain verification reports broken linkage. Serialize appends
            # with a transaction-scoped Postgres advisory lock, keyed per
            # schema (one schema in a single-app install) so unrelated
            # chains do not contend.
            with transaction.atomic():
                if connection.vendor == "postgresql":
                    lock_key = zlib.crc32(
                        f"audit.chain:{event['tenant_schema']}".encode()
                    )
                    with connection.cursor() as cursor:
                        cursor.execute(
                            "SELECT pg_advisory_xact_lock(%s)", [lock_key]
                        )

                # Get the hash of the most recent event for this tenant for chaining
                last_event = (
                    AuditEventModel.objects.order_by("-created_at", "-id").values("event_hash").first()
                )
                previous_hash = last_event["event_hash"] if last_event else "genesis"

                # Compute chained hash over the deterministic DB-stored fields
                # (verifiable — see AUDIT_HASHED_FIELDS / compute_event_hash).
                computed_hash = compute_event_hash(previous_hash, {**event, "previous_hash": previous_hash})

                AuditEventModel.objects.create(
                    actor_id=event["actor_id"],
                    actor_email=event["actor_email"],
                    actor_role=event["actor_role"],
                    action=event["action"],
                    target_type=event["target_type"],
                    target_id=event["target_id"],
                    severity=event["severity"],
                    before_state=event["before_state"],
                    after_state=event["after_state"],
                    metadata=event["metadata"],
                    request_id=event["request_id"],
                    ip_address=event["ip_address"],
                    previous_hash=previous_hash,
                    event_hash=computed_hash,
                )
        except Exception as exc:
            # Logging must never crash the calling code
            logger.exception("Failed to persist audit event: %s", exc)

        return event

    def log_correction(
        self,
        *,
        actor: Any,
        original_event_id: str,
        reason: str,
        corrected_fields: dict,
        request: Any = None,
    ) -> dict:
        """
        Log a controlled correction to a previous audit event.
        This does NOT modify the original — it appends a CORRECTION event.
        """
        return self.log(
            actor=actor,
            action=AuditEventAction.CORRECTION,
            target_type="audit_event",
            target_id=original_event_id,
            severity=AuditEventSeverity.WARNING,
            metadata={
                "correction_reason": reason,
                "corrected_fields": corrected_fields,
            },
            request=request,
        )
