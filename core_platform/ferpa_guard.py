"""
FERPA access guard for education-record endpoints.

Breach-prevention controls from the incident response runbook
(docs/lms-upgrade/INCIDENT-RESPONSE-RUNBOOK.md §3 — the first
triage source is the admin Audit Trail panel filtered to
severity=warning/critical, and a FERPA education-record breach's
access evidence is the audit export):

- **Per-student access-frequency logging** — every
  ``user.record_accessed`` / ``education_record.exported`` event
  carries the current window's access counters, so a record's
  access history is queryable straight from the audit trail.
  (Bulk reads — lists and matrices spanning many students —
  log the actor's counters via ``guard_record_bulk_access``.)
- **Burst alerting** — an actor reading many records, many
  actors reading one student's record, or an actor exporting
  many records within the window raises an
  ``education_record.burst_alert`` audit event (WARNING,
  escalating to CRITICAL at 3x the threshold — sustained
  anomalies are SEV-2 per the runbook), latched once per window
  so a burst produces one alert, not one per request. The alert
  is also written to the log stream that feeds metrics/SIEM.

Counters live in the shared cache (Redis in production) using
fixed windows, mirroring the rate limiter in core_platform.api.
The guard fails open: if the cache is unavailable, access is
never blocked and alerts are simply not raised — availability
of the LMS outranks a monitoring gap.
"""

from __future__ import annotations

import logging
import time

from django.core.cache import cache

from core_platform.audit import (
    AuditEventAction,
    AuditEventSeverity,
    AuditLogger,
)

logger = logging.getLogger(__name__)

#: Window (seconds) for access-frequency and burst counters.
ACCESS_WINDOW = 900  # 15 minutes

#: Record reads per actor per window before an alert is raised.
#: A registrar running batch transcript checks can legitimately
#: read dozens of records, so this is an alert — not a block.
ACCESS_BURST_THRESHOLD = 50

#: Total reads of one student's record per window before an
#: alert is raised (many distinct viewers on one record is the
#: classic "snooping on a student" pattern).
STUDENT_ACCESS_BURST_THRESHOLD = 30

#: Exports per actor per window before an alert is raised.
#: Exports are heavy, complete documents — a burst of them is
#: the strongest bulk-collection signal.
EXPORT_BURST_THRESHOLD = 10

#: Severity escalates to CRITICAL at this multiple of the
#: threshold (runbook §2: sustained anomalies are SEV-2).
CRITICAL_MULTIPLE = 3


def _window_start() -> int:
    now = int(time.time())
    return now - (now % ACCESS_WINDOW)


def _counter(key: str) -> int:
    """Increment a fixed-window counter; 1 when the cache is down."""
    try:
        # Atomic create-if-absent: first hit initializes the
        # counter; everyone else increments. The TTL is set only
        # on creation, so a window never outlives its slot.
        if not cache.add(key, 1, timeout=ACCESS_WINDOW + 1):
            try:
                return cache.incr(key)
            except ValueError:
                return 1  # expired between add and incr
        return 1
    except Exception:
        return 1


def _bucket(scope: str, *parts) -> int:
    key = "ferpa:{}:{}:{}".format(scope, ":".join(str(p) for p in parts), _window_start())
    return _counter(key)


def _already_alerted(latch_id: str) -> bool:
    """True when this burst already raised an alert this window."""
    key = f"ferpa:alerted:{latch_id}:{_window_start()}"
    try:
        return not cache.add(key, 1, timeout=ACCESS_WINDOW + 1)
    except Exception:
        return True  # cache down — don't re-alert every request


def _raise_burst_alert(
    actor,
    target_user,
    kind: str,
    count: int,
    threshold: int,
    latch_id: str,
    request=None,
    extra=None,
) -> None:
    """Emit the burst alert (audited + logged), once per window."""
    if _already_alerted(latch_id):
        return
    severity = (
        AuditEventSeverity.CRITICAL
        if count >= threshold * CRITICAL_MULTIPLE
        else AuditEventSeverity.WARNING
    )
    AuditLogger().log(
        actor=actor,
        action=AuditEventAction.EDUCATION_RECORD_BURST,
        target_type="user",
        target_id=target_user.id,
        severity=severity,
        request=request,
        metadata={
            "alert": "education_record_burst",
            # read_actor | read_student | export
            "kind": kind,
            "count": count,
            "threshold": threshold,
            "window_seconds": ACCESS_WINDOW,
            **(extra or {}),
            "runbook": (
                "INCIDENT-RESPONSE-RUNBOOK.md §3: triage via the "
                "Audit Trail panel (severity=warning/critical); "
                "the audit export is the access evidence for the "
                "registrar and institution counsel (§6)."
            ),
        },
    )
    logger.warning(
        "FERPA BURST | kind=%s | actor=%s (%s) | target_user=%s | count=%s (threshold %s per %ss)",
        kind,
        actor.id,
        actor.role,
        target_user.id,
        count,
        threshold,
        ACCESS_WINDOW,
    )


def guard_record_access(actor, student, request=None) -> dict:
    """Record one education-record read; check for access bursts.

    Returns the per-student access-frequency counters for the
    current window, for embedding in the FERPA access audit
    event (per-student access-frequency logging).
    """
    counts = {
        "actor_accesses": _bucket("actor_read", actor.id),
        "student_accesses": _bucket("student_read", student.id),
        "pair_accesses": _bucket("pair_read", actor.id, student.id),
        "window_seconds": ACCESS_WINDOW,
    }
    if counts["actor_accesses"] >= ACCESS_BURST_THRESHOLD:
        _raise_burst_alert(
            actor,
            student,
            "read_actor",
            counts["actor_accesses"],
            ACCESS_BURST_THRESHOLD,
            f"read_actor:{actor.id}",
            request,
        )
    if counts["student_accesses"] >= STUDENT_ACCESS_BURST_THRESHOLD:
        _raise_burst_alert(
            actor,
            student,
            "read_student",
            counts["student_accesses"],
            STUDENT_ACCESS_BURST_THRESHOLD,
            f"read_student:{student.id}",
            request,
        )
    return counts


def guard_record_bulk_access(actor, request=None) -> dict:
    """Record one bulk read (a list/matrix spanning many students).

    Bulk reads surface many students at once, so there is no
    single student to attribute the read to — only the actor's
    frequency is tracked. The counter bucket is shared with
    per-student reads, so rotating endpoints cannot dilute a
    burst: every education-record read draws on one actor
    budget per window.
    """
    accesses = _bucket("actor_read", actor.id)
    if accesses >= ACCESS_BURST_THRESHOLD:
        _raise_burst_alert(
            actor,
            actor,
            "read_actor",
            accesses,
            ACCESS_BURST_THRESHOLD,
            f"read_actor:{actor.id}",
            request,
        )
    return {
        "actor_accesses": accesses,
        "window_seconds": ACCESS_WINDOW,
    }


def guard_record_export(actor, student, request=None) -> dict:
    """Record one education-record export; check for export bursts."""
    exports = _bucket("actor_export", actor.id)
    if exports >= EXPORT_BURST_THRESHOLD:
        _raise_burst_alert(
            actor, student, "export", exports, EXPORT_BURST_THRESHOLD, f"export:{actor.id}", request
        )
    return {
        "actor_exports": exports,
        "window_seconds": ACCESS_WINDOW,
    }


def guard_record_bulk_export(actor, students_count=0, request=None) -> dict:
    """Record one bulk export (a roster document spanning many students).

    A per-course export (attendance roster, cohort report) has no
    single subject to attribute to, so — exactly like
    ``guard_record_bulk_access`` — only the actor's frequency is
    tracked. It draws on the **same** ``actor_export`` bucket as
    per-student exports, so exporting one student's record 9 times
    plus one roster still trips the burst: rotating scopes cannot
    dilute a bulk-collection run. ``students_count`` is recorded on
    the alert as the blast radius, not used to gate it.
    """
    exports = _bucket("actor_export", actor.id)
    if exports >= EXPORT_BURST_THRESHOLD:
        _raise_burst_alert(
            actor,
            actor,
            "export",
            exports,
            EXPORT_BURST_THRESHOLD,
            f"export:{actor.id}",
            request,
            extra={"students_in_document": students_count},
        )
    return {
        "actor_exports": exports,
        "students_in_document": students_count,
        "window_seconds": ACCESS_WINDOW,
    }
