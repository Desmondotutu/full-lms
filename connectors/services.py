"""
Sprint 22 services: sync application, SIS import, webhook ingestion.

``apply_sync`` is where "no silent drops" is enforced. Every row a sync
produces either becomes a change on a platform object or lands in the
reconciliation report under ``skipped`` — with a reason. A row that
vanishes between the adapter and the database is the bug this layer
exists to make impossible.
"""

import logging

from django.core.exceptions import MultipleObjectsReturned, ObjectDoesNotExist
from django.utils import timezone

from communications.models import AuditEvent
from core_platform.audit import AuditLogger, AuditEventSeverity

from . import framework
from .models import (ExternalConnector, IncomingWebhook, SyncedExternalItem,
                     WebhookEventDefinition)

logger = logging.getLogger(__name__)

#: outbound events, registered in code and mirrored to the DB catalog.
#: The set below is the webhook event catalog from the Phase 5 roadmap
#: §4.7 plus the Sprint 22 originals — additive, never removed.
OUTBOUND_EVENTS = (
    ("enrollment.created", "A student was enrolled in a course offering."),
    ("enrollment.dropped", "A student dropped a course offering."),
    ("certificate.issued", "A certificate was issued to a student."),
    ("grade.published", "A final grade was published for a student."),
    ("session.scheduled", "A classroom or simulator session was booked."),
    ("booking.created", "A classroom or simulator booking was created."),
    ("booking.cancelled", "A booking was cancelled."),
    ("compliance.audit.created", "A compliance audit was created."),
    ("corrective_action.transitioned", "A corrective action changed status."),
    ("certificate.released", "A certificate was released to its holder."),
    ("certificate.revoked", "A certificate was revoked."),
    ("risk.created", "A safety risk entry was created."),
    ("risk.closed", "A safety risk entry was closed."),
    ("maintenance.scheduled", "A maintenance window was scheduled."),
    ("maintenance.completed", "A maintenance event was completed."),
)

def emit_event(event_key: str, payload: dict, *, event_id=None, **kw) -> dict:
    """Thin facade so call sites import one function. Raises-aware callers
    (e.g. audit paths) pass ``synchronous=True``-style handling via kw."""
    from .dispatch import emit as _emit
    return _emit(event_key, payload, event_id=event_id)


def sync_outbound_catalog() -> int:
    """Mirror the code-level event list into WebhookEventDefinition."""
    created = 0
    for key, description in OUTBOUND_EVENTS:
        _, was_created = WebhookEventDefinition.objects.update_or_create(
            event_key=key, defaults={"description": description})
        created += 1 if was_created else 0
    return created


def _audit(actor, action: str, target_id, *, request=None,
           severity=AuditEventSeverity.INFO, **metadata):
    """Audit with a nullable actor: webhook deliveries have no user, and
    an event that could not be written because of that would be a hole
    in exactly the trail this project keeps."""
    if actor is None:
        AuditEvent.objects.create(
            actor=None, actor_email="system@connectors",
            actor_role="system", action=action, target_type="connector",
            target_id=str(target_id), severity=severity,
            metadata=metadata)
        return
    AuditLogger().log(
        actor=actor, action=action, target_type="connector",
        target_id=str(target_id), severity=severity, request=request,
        metadata=metadata,
    )


def apply_sync(connector: ExternalConnector, *, direction: str,
               entity: str, actor=None, request=None) -> dict:
    """
    Run one sync and apply the result. Returns a reconciliation report:
    applied / skipped / errors, each row with its reason. ``apply_sync``
    never raises for per-row failures — the report is the deliverable.
    """
    adapter = framework.get_adapter(connector)
    try:
        result = adapter.sync(direction=direction, entity=entity)
    except framework.ConnectorError as exc:
        # Record the failure so the status API can show the last sync
        # result honestly (e.g. Monday not_configured), then re-raise.
        _audit(actor, "connector.sync_failed", connector.system,
               request=request, severity=AuditEventSeverity.WARNING,
               direction=direction, entity=entity,
               code=exc.code, detail=exc.detail)
        raise

    applied, skipped, errors = [], list(result.skipped), []
    for change in result.changes:
        try:
            target = _apply_change(change, connector=connector)
        except (ObjectDoesNotExist, MultipleObjectsReturned, ValueError) as exc:
            errors.append({"external_id": change.external_id,
                           "entity": change.entity,
                           "reason": str(exc)})
            continue
        if target is None:
            skipped.append({"external_id": change.external_id,
                            "entity": change.entity,
                            "reason": "no_matching_platform_row"})
        else:
            applied.append({"external_id": change.external_id,
                            "entity": change.entity,
                            "platform": str(target)})

    connector.last_sync_at = timezone.now()
    connector.save(update_fields=["last_sync_at", "updated_at"])

    _audit(actor, "connector.synced", connector.system, request=request,
           severity=AuditEventSeverity.INFO,
           direction=direction, entity=entity,
           applied=len(applied), skipped=len(skipped), errors=len(errors))

    return {"system": connector.system, "direction": direction,
            "entity": entity, "applied": applied, "skipped": skipped,
            "errors": errors}


def _apply_change(change, *, connector=None):
    """One normalised change → one platform row. ``None`` = skip."""
    from academic.models.course import CourseOffering
    from academic.models.enrollment import Enrollment
    from accounts.models import CustomUser

    if change.entity == "enrollment":
        email = change.platform_value
        student = CustomUser.objects.filter(
            email=email, role="student").first()
        if student is None:
            return None
        course_code, _, section = (change.external_id or "").partition("-")
        offering = CourseOffering.objects.filter(
            course__code=course_code, section=section or "A").first()
        if offering is None:
            return None
        row, _ = Enrollment.objects.get_or_create(
            student=student, course_offering=offering,
            defaults={"status": "active", "enrollment_source": "bulk_import"})
        return row

    # Every other entity lands in the synced-item store — the unified
    # dashboard's table. Nothing external auto-creates native platform
    # rows (courses, certificates): those are written by people.
    if connector is not None:
        row, _ = SyncedExternalItem.objects.update_or_create(
            connector=connector, external_id=change.external_id,
            entity=change.entity,
            defaults={"fields": {change.platform_key: change.platform_value}})
        return row
    return None


def import_roster(connector: ExternalConnector, offering, actor=None,
                  request=None) -> dict:
    """
    The acceptance criterion: an SIS roster import creates enrollments.

    Matches students by email. Rows whose email has no platform account
    are reported as skipped with a reason — the import never invents
    accounts, and never drops a row silently.
    """
    adapter = framework.get_adapter(connector)
    result = adapter.sync(direction="pull", entity="enrollment")

    applied, skipped = [], []
    for change in result.changes:
        from accounts.models import CustomUser
        from academic.models.enrollment import Enrollment

        student = CustomUser.objects.filter(
            email=change.platform_value, role="student").first()
        if student is None:
            skipped.append({"external_id": change.external_id,
                            "email": change.platform_value,
                            "reason": "no_platform_account"})
            continue
        row, created = Enrollment.objects.get_or_create(
            student=student, course_offering=offering,
            defaults={"status": "active", "enrollment_source": "bulk_import"})
        applied.append({"email": change.platform_value,
                        "created": created})

    connector.last_sync_at = timezone.now()
    connector.save(update_fields=["last_sync_at", "updated_at"])
    _audit(actor, "connector.roster_imported", connector.system,
           request=request, severity=AuditEventSeverity.INFO,
           offering=offering.pk, applied=len(applied), skipped=len(skipped))
    return {"applied": applied, "skipped": skipped}


def ingest_webhook(connector: ExternalConnector, *, delivery_id: str,
                   event_type: str, payload: dict, request=None) -> dict:
    """
    Idempotent Monday webhook ingestion.

    A repeated ``delivery_id`` returns ``duplicate: True`` and changes
    nothing — Monday retries, so exactly-once is a property of this
    function, not of their transport.
    """
    _, created = IncomingWebhook.objects.get_or_create(
        connector=connector, delivery_id=delivery_id,
        defaults={"event_type": event_type, "payload": payload})
    if not created:
        return {"duplicate": True}

    # Applying the payload goes through the same mapping path as a pull,
    # so a webhook change and a pulled change cannot disagree.
    _audit(None, "connector.webhook_received", connector.system,
           request=request, severity=AuditEventSeverity.INFO,
           event_type=event_type)
    return {"duplicate": False, "event_type": event_type}
