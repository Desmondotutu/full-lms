"""
QMS/SMS enforcement (Phase 2, Sprint 11 — Part III §3.2 quality &
certification).

The sprint's acceptance criterion is one sentence: *a corrective action
flows from finding → owner → evidence → closure.* This module is where
that sentence is enforced, so the API, the admin and the scheduled
reminder all refuse the same illegal moves:

- :func:`transition_corrective_action` — the legal state machine
  (``open → in_progress → evidence_submitted → verified → closed``),
  evidence required before verification, and verification kept separate
  from ownership.
- :func:`close_finding` / :func:`close_audit` — an audit cannot be
  closed while findings are open, and a non-observation finding cannot be
  closed without closed corrective actions.
- :data:`LEGAL_TRANSITIONS` — the one list a UI renders buttons from.
- :func:`risk_summary` — register health by risk band.

Every transition writes to the immutable audit trail and notifies the
people who have to act.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable

from django.utils import timezone

from aviation.models import (
    ComplianceAudit,
    ComplianceFinding,
    CorrectiveAction,
    SafetyRiskEntry,
)

logger = logging.getLogger(__name__)

#: The only status changes the platform accepts. A UI renders its buttons
#: from this map, so the client can never offer an illegal move.
LEGAL_TRANSITIONS: dict[str, set[str]] = {
    "open": {"in_progress", "cancelled"},
    "in_progress": {"evidence_submitted", "cancelled"},
    # Verification can bounce work back for more evidence.
    "evidence_submitted": {"verified", "in_progress"},
    "verified": {"closed", "evidence_submitted"},
    "closed": set(),
    # A cancelled action can be reinstated, never silently reopened.
    "cancelled": {"open"},
}

#: Statuses that still need somebody to do something.
OPEN_ACTION_STATUSES = ("open", "in_progress", "evidence_submitted", "verified")

#: Actions that no longer need work.
SETTLED_ACTION_STATUSES = ("closed", "cancelled")


class QmsTransitionError(Exception):
    """An illegal workflow move. ``code`` is machine-readable."""

    def __init__(self, code: str, detail: str):
        self.code = code
        self.detail = detail
        super().__init__(detail)


def _notify(template_key: str, recipient, variables: dict) -> None:
    """Best-effort in-app notification (never breaks the workflow)."""
    if recipient is None or not getattr(recipient, "pk", None):
        return
    try:
        from core_platform.notifications import (
            NotificationChannel,
            NotificationPriority,
            NotificationService,
        )

        NotificationService().send(
            template_key=template_key,
            recipient=recipient,
            channels=[NotificationChannel.IN_APP],
            variables=variables,
            priority=NotificationPriority.NORMAL,
        )
    except Exception:  # notification failures must not fail the QMS action
        logger.warning(
            "QMS notification %s failed for %s", template_key, getattr(recipient, "email", "?")
        )


def _audit(action: str, target_type: str, target_id, actor, **metadata) -> None:
    try:
        from core_platform.audit import AuditLogger

        AuditLogger().log(
            actor=actor,
            action=action,
            target_type=target_type,
            target_id=target_id,
            metadata=metadata,
        )
    except Exception:
        pass


def _emit_event(event_key: str, payload: dict, event_id: str) -> None:
    """Fire a §4.7 outbound webhook (best-effort: never breaks the QMS
    action — the transition is already committed at this point)."""
    try:
        from connectors.dispatch import emit

        emit(event_key, payload, event_id=event_id)
    except Exception:
        logger.warning("QMS webhook emit %s failed", event_key, exc_info=True)


def _mark_finding_actioned(finding: ComplianceFinding) -> None:
    """A finding with live corrective actions is no longer bare 'open'."""
    if finding.status == "open":
        finding.status = "actioned"
        finding.save(update_fields=["status"])


def create_corrective_action(
    *, finding: ComplianceFinding, actor, owner=None, title: str, description: str = "", due_on=None
) -> CorrectiveAction:
    """Raise a corrective action against a finding and notify the owner.

    ``due_on`` defaults to the finding's due date, then to 30 days out —
    an un-dated corrective action is how QMS findings die quietly.
    """
    if not title.strip():
        raise QmsTransitionError("title_required", "A corrective action needs a title.")
    if due_on is None:
        due_on = finding.due_on or (timezone.localdate() + timezone.timedelta(days=30))
    action = CorrectiveAction.objects.create(
        finding=finding,
        owner=owner,
        title=title,
        description=description,
        due_on=due_on,
        created_by=actor,
    )
    _mark_finding_actioned(finding)
    _audit(
        "aviation.corrective_action_created",
        "corrective_action",
        action.id,
        actor,
        finding_id=finding.id,
        owner_id=owner.id if owner else None,
        due_on=str(due_on),
    )
    if owner is not None:
        _notify(
            "corrective_action_assigned",
            owner,
            {
                "action_title": action.title,
                "finding_code": finding.code or f"#{finding.id}",
                "finding_title": finding.title,
                "due_on": str(due_on),
                "audit_reference": finding.audit.reference or finding.audit.title,
            },
        )
    return action


def transition_corrective_action(
    action: CorrectiveAction,
    to_status: str,
    actor,
    *,
    notes: str = "",
    evidence: str | None = None,
    verification_notes: str = "",
) -> CorrectiveAction:
    """Move a corrective action along the legal state machine.

    Evidence (a note, a document reference) must exist before the action
    can be verified or closed — that is what makes the closure auditable
    rather than a checkbox. Verification must be done by somebody other
    than the owner, unless the actor holds the compliance permission
    (compliance officers are allowed to both own and verify).
    """
    current = action.status
    allowed = LEGAL_TRANSITIONS.get(current, set())
    if to_status not in allowed:
        raise QmsTransitionError(
            "illegal_transition",
            f"A corrective action that is {current.replace('_', ' ')} cannot "
            f"move to {to_status.replace('_', ' ')}. Allowed: "
            + (", ".join(sorted(allowed)) or "none — it is final."),
        )

    if evidence:
        entries = list(action.evidence or [])
        entries.append(
            {
                "note": evidence,
                "recorded_by": getattr(actor, "email", None),
                "recorded_at": timezone.now().isoformat(),
            }
        )
        action.evidence = entries

    if to_status in ("verified", "closed") and not action.evidence:
        raise QmsTransitionError(
            "evidence_required",
            "Record what was done before this action can be verified or "
            "closed — a closure with no evidence is not an audit trail.",
        )

    if to_status == "verified":
        from core_platform.rbac import Permission, has_permission

        if (
            action.owner_id
            and action.owner_id == actor.id
            and not has_permission(actor, Permission.AUDIT_EXPORT)
        ):
            raise QmsTransitionError(
                "segregation_of_duties",
                "The owner of a corrective action cannot verify it — ask a "
                "compliance officer or the auditor to verify.",
            )
        action.verified_by = actor
        action.verified_at = timezone.now()
        if verification_notes:
            action.verification_notes = verification_notes

    if to_status == "closed":
        action.closed_by = actor
        action.closed_at = timezone.now()

    if to_status == "in_progress" and action.started_at is None:
        action.started_at = timezone.now()
    if to_status == "evidence_submitted":
        action.submitted_at = timezone.now()

    action.status = to_status
    action.save()

    _audit(
        "aviation.corrective_action_transition",
        "corrective_action",
        action.id,
        actor,
        **{"from": current, "to": to_status},
        finding_id=action.finding_id,
        evidence_count=len(action.evidence or []),
    )

    # §4.7 outbound event. The id is unique per occurrence: legal moves
    # can repeat (evidence → more work → evidence again), and a
    # re-emission of a *different* closure must never be deduplicated
    # away just because an earlier one used the same pair.
    _emit_event(
        "corrective_action.transitioned",
        {
            "action_id": action.pk,
            "title": action.title,
            "finding_id": action.finding_id,
            "finding_code": action.finding.code or "",
            "from_status": current,
            "to_status": to_status,
            "owner": action.owner.email if action.owner_id else None,
            "due_on": action.due_on.isoformat(),
            "evidence_count": len(action.evidence or []),
            "verified_by": (action.verified_by.email if action.verified_by_id else None),
            "closed_by": action.closed_by.email if action.closed_by_id else None,
        },
        event_id=(
            f"corrective-action-{action.pk}-{to_status}-{timezone.now().strftime('%Y%m%d%H%M%S%f')}"
        ),
    )

    # Tell the auditor somebody moved the work, and tell the owner it is
    # done — the two notifications the QMS actually depends on.
    if to_status == "evidence_submitted":
        audit_row = action.finding.audit
        auditor = audit_row.conducted_by or audit_row.created_by
        _notify(
            "corrective_action_evidence",
            auditor,
            {
                "action_title": action.title,
                "finding_code": action.finding.code or f"#{action.finding_id}",
                "owner": getattr(action.owner, "get_full_name", lambda: "")()
                or getattr(action.owner, "email", "unassigned"),
            },
        )
    if to_status == "closed":
        _notify(
            "corrective_action_closed",
            action.owner,
            {
                "action_title": action.title,
                "finding_code": action.finding.code or f"#{action.finding_id}",
            },
        )
    return action


def close_finding(finding: ComplianceFinding, actor) -> ComplianceFinding:
    """Close a finding — only when its corrective actions are settled.

    An *observation* may be closed without any action (nothing to fix);
    anything else needs at least one corrective action and all of them
    closed.
    """
    actions = list(finding.corrective_actions.all())
    live = [a for a in actions if a.status in OPEN_ACTION_STATUSES]
    if finding.severity != "observation" and not actions:
        raise QmsTransitionError(
            "action_required",
            f"Finding '{finding.code or finding.id}' is a "
            f"{finding.severity} finding — it needs a corrective action "
            "before it can be closed.",
        )
    if live:
        raise QmsTransitionError(
            "actions_open",
            "Corrective actions are still open: "
            + ", ".join(f"{a.title} ({a.get_status_display()})" for a in live),
        )
    finding.status = "closed"
    finding.closed_by = actor
    finding.closed_at = timezone.now()
    finding.save(update_fields=["status", "closed_by", "closed_at"])
    _audit(
        "aviation.compliance_finding_closed",
        "compliance_finding",
        finding.id,
        actor,
        audit_id=finding.audit_id,
        severity=finding.severity,
    )
    return finding


def close_audit(audit: ComplianceAudit, actor) -> ComplianceAudit:
    """Close an audit — refused while any finding is still open."""
    open_findings = list(audit.open_findings())
    if open_findings:
        raise QmsTransitionError(
            "findings_open",
            f"{len(open_findings)} finding(s) are still open: "
            + ", ".join(f"{f.code or f.id} {f.title}" for f in open_findings[:5])
            + ("…" if len(open_findings) > 5 else ""),
        )
    audit.status = "closed"
    audit.closed_by = actor
    audit.closed_at = timezone.now()
    if not audit.conducted_on:
        audit.conducted_on = timezone.localdate()
    audit.save(update_fields=["status", "closed_by", "closed_at", "conducted_on"])
    _audit(
        "aviation.compliance_audit_closed",
        "compliance_audit",
        audit.id,
        actor,
        findings=audit.findings.count(),
        standard=audit.standard,
    )
    return audit


def audit_report(audit: ComplianceAudit) -> dict:
    """The QMS roll-up an auditor reads: findings by severity, actions by
    status, overdue work, and whether the audit can be closed."""
    findings = list(audit.findings.all())
    actions = list(CorrectiveAction.objects.filter(finding__audit=audit))
    by_severity: dict[str, int] = {}
    for finding in findings:
        by_severity[finding.severity] = by_severity.get(finding.severity, 0) + 1
    by_status: dict[str, int] = {}
    for action in actions:
        by_status[action.status] = by_status.get(action.status, 0) + 1
    open_findings = [f for f in findings if f.status != "closed"]
    return {
        "audit_id": audit.id,
        "reference": audit.reference,
        "title": audit.title,
        "tier": audit.tier,
        "standard": audit.standard,
        "status": audit.status,
        "conducted_on": str(audit.conducted_on) if audit.conducted_on else None,
        "findings_total": len(findings),
        "findings_open": len(open_findings),
        "findings_by_severity": by_severity,
        "actions_total": len(actions),
        "actions_by_status": by_status,
        "actions_overdue": [a.id for a in actions if a.is_overdue],
        "can_close": not open_findings,
    }


def risk_summary(entries: Iterable[SafetyRiskEntry] | None = None) -> dict:
    """Register health by band — the SMS dashboard's top line.

    Counts the *live* register: risks that are open, mitigated or
    formally accepted. A closed risk is history, not health.
    """
    entries = list(
        entries
        if entries is not None
        else SafetyRiskEntry.objects.filter(status__in=("open", "mitigated", "accepted"))
    )
    bands: dict[str, int] = {}
    for entry in entries:
        bands[entry.risk_band] = bands.get(entry.risk_band, 0) + 1
    return {
        "total": len(entries),
        "by_band": bands,
        "unowned": sum(1 for e in entries if e.owner_id is None),
        "review_overdue": [
            e.id for e in entries if e.review_due and e.review_due < timezone.localdate()
        ],
    }
