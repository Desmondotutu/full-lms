"""
Security-incident workflow service (T-ISO-02).

Detection → containment → notification → closure, audited on every
transition, escalating through the QMS NCR/CAPA machinery. Notification
timelines and the authority to notify are read from settings so the D6/D7
rulings plug in without code changes.
"""
from __future__ import annotations

import logging
import uuid

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from core_platform.audit import AuditLogger

logger = logging.getLogger(__name__)

# Notification defaults — overridable via settings (D6/D7 rulings).
DEFAULT_NOTIFICATION_DEADLINE_HOURS = 24
DEFAULT_NOTIFICATION_AUTHORITY = "institution_admin"


def _notification_deadline_hours() -> int:
    return int(getattr(settings, "SECURITY_INCIDENT_NOTIFY_DEADLINE_HOURS",
                      DEFAULT_NOTIFICATION_DEADLINE_HOURS))


def _notification_authority() -> str:
    return getattr(settings, "SECURITY_INCIDENT_NOTIFY_AUTHORITY",
                   DEFAULT_NOTIFICATION_AUTHORITY)


def _audit(*, actor, action, target_type, target_id, metadata=None):
    try:
        AuditLogger().log(
            actor=actor,
            action=action,
            target_type=target_type,
            target_id=target_id,
            metadata=metadata or {},
        )
    except Exception:
        logger.debug("security incident audit failed", exc_info=True)


def create_incident(*, actor, title, description="", severity="medium",
                    reference="", open_capa: bool = True):
    """Open a security incident; optionally auto-create a CAPA/CorrectiveAction.

    Every creation is audited; the CAPA is linked so closure is traceable. The
    CAPA follows the NCR→CAPA pattern: an incident raises a compliance finding
    (the non-conformance), then a corrective action, so the existing QMS state
    machine applies unchanged.
    """
    from aviation.models import (
        ComplianceAudit,
        ComplianceFinding,
        CorrectiveAction,
        SecurityIncident,
    )
    from academic.models import Institution

    institution = getattr(actor, "institution", None)
    if institution is None:
        institution = Institution.objects.first()
    if institution is None:
        raise ValueError("Cannot open a security-incident CAPA without an institution.")

    reference = reference or f"SEC-{uuid.uuid4().hex[:8].upper()}"
    with transaction.atomic():
        incident = SecurityIncident.objects.create(
            reference=reference,
            title=title,
            description=description,
            severity=severity,
            reported_by=actor,
        )
        if open_capa:
            audit = ComplianceAudit.objects.create(
                institution=institution,
                title=f"Security incident audit — {title}",
                standard="part_is",
                tier="tier1",
                iso_9001_clause="8.7",
            )
            finding = ComplianceFinding.objects.create(
                audit=audit,
                title="Security incident (NCR)",
                description=description,
                severity="major" if severity in ("high", "critical") else "minor",
                category="Information security",
                iso_9001_clause="10.2",
            )
            capa = CorrectiveAction.objects.create(
                finding=finding,
                owner=actor,
                title=f"CAPA — {title}",
                description=("Security incident CAPA: " + description),
                due_on=timezone.localdate() + timezone.timedelta(days=10),
            )
            incident.corrective_action = capa
            incident.save(update_fields=["corrective_action"])

        _audit(
            actor=actor,
            action="security.incident_created",
            target_type="security_incident",
            target_id=incident.pk,
            metadata={"reference": incident.reference, "severity": severity},
        )
    return incident


def transition_incident(*, incident, actor, new_stage, notify_authority=False):
    """Advance a security incident. Notification deadline/authority from settings."""
    from aviation.models import SecurityIncident

    incident.transition(new_stage, actor=actor, notify_authority=notify_authority)
    _audit(
        actor=actor,
        action=f"security.incident_{new_stage}",
        target_type="security_incident",
        target_id=incident.pk,
        metadata={"reference": incident.reference},
    )
    if new_stage == "notified" and notify_authority:
        _audit(
            actor=actor,
            action="security.notification_sent",
            target_type="security_incident",
            target_id=incident.pk,
            metadata={
                "reference": incident.reference,
                "authority": _notification_authority(),
                "deadline_hours": _notification_deadline_hours(),
            },
        )
    return incident
