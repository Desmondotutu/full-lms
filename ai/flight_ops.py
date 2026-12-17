"""
Sprint 30 — AI-generated flight briefings and AI-powered flight debriefs
(Mapping doc rows #35–36).

Two feature services on top of the training-record data Sprint 8 exposed.
They are deliberately *additive*: nothing here writes to the flight log, the
checks or the endorsements — the AI reads the record and drafts a document,
and the existing Sprint 18 human-in-the-loop engine owns everything that
happens next. A briefing or debrief a student can see is an
:class:`~ai.ops_models.AIContentDraft` with kind ``flight_briefing`` /
``flight_debrief``, so the "no AI output reaches a student without a second
pair of eyes" rule is enforced by the same code that enforces it everywhere
else rather than by a parallel review flow invented for aviation.

The pattern is :mod:`ai.tutor`'s, with the course corpus swapped for the
pilot's own record:

**Authorise first.** Reads go through
:func:`aviation.services.training_record.can_view_record` — a student may
draft from their *own* record, training staff may draft from their students'.
There is no third answer, and this module does not re-state the rule.

**Guardrails before the money.** A briefing or debrief with nothing to
ground on (a student with no logged flights, an unknown log entry) is refused
before :func:`ai.ops.generate` is called — the platform never pays to
summarise an empty record.

**PII is stripped before it reaches a provider.** The material text is
redacted through :func:`ai.hardening.redact_pii` — the *redacted* form is
what is sent, so a student email that found its way into a remark never
reaches a vendor. (The context builder already omits name and email; the
redaction pass is the belt to that brace.)

**The target is recorded, not inferred.** The draft's ``target`` JSON carries
``student_id`` (and ``flight_log_id`` for a debrief). That is what the read
path filters on, so student A's published briefing is never visible to
student B — :func:`ai.drafts.student_visible` alone filters by kind, which
for per-pilot documents would leak across students.
"""

from __future__ import annotations

from django.db import transaction

from . import drafts, ops

BRIEFING_FEATURE = "flight_briefing"
DEBRIEF_FEATURE = "flight_debrief"

#: How many recent log entries / checks the material carries. A briefing
#: grounded in 400 rows is not a briefing, it is the record restated.
_RECENT_ENTRIES = 6
_RECENT_CHECKS = 4


# ── Refusals ─────────────────────────────────────────────────────────────────


class FlightAIRefused(Exception):
    """
    A refusal with an HTTP meaning attached.

    403 — the actor may not read this record at all; 404 — the named record
    does not exist (or belongs to another student, which is the same thing to
    the caller); 409 — the record is there but gives the model nothing to
    ground on.
    """

    def __init__(self, detail: str, *, code: str = "refused", status: int = 409, remediation=None):
        super().__init__(detail)
        self.detail = detail
        self.code = code
        self.status = status
        self.remediation = remediation or {}


# ── Authorisation ────────────────────────────────────────────────────────────


def _authorise(actor, student) -> None:
    """The one read rule, borrowed whole from the training-record service."""
    from aviation.services.training_record import can_view_record

    if actor is None or not getattr(actor, "is_authenticated", False):
        raise FlightAIRefused("You must be signed in.", code="anonymous", status=403)
    if not can_view_record(actor, student):
        raise FlightAIRefused(
            "You may only draft AI documents from your own training record, "
            "or from a student's if you are their training staff.",
            code="not_permitted",
            status=403,
        )


def _resolve_student(actor, student_id) -> object:
    """The student whose record the document is grounded in."""
    from accounts.models import CustomUser

    if student_id in (None, "", "me"):
        return actor
    try:
        return CustomUser.objects.get(pk=int(student_id))
    except (CustomUser.DoesNotExist, ValueError, TypeError):
        raise FlightAIRefused(
            "That student does not exist.", code="no_student", status=404
        ) from None


# ── Grounding material ───────────────────────────────────────────────────────


def _material_for_briefing(student) -> str:
    """
    The record, compact enough to ground a pre-flight document.

    Hours summary, the most recent log entries and the most recent checks —
    the three things an instructor opens a record to see before a lesson.
    A student with no history at all is refused *before* spend: there is
    nothing to brief from, and inventing a syllabus would be worse.
    """
    from aviation.models import FlightLogEntry, TrainingCheck
    from aviation.services.training_record import hours_summary

    hours = hours_summary(student)
    entries = list(
        FlightLogEntry.objects.filter(student=student)
        .select_related("aircraft_type", "stage")
        .order_by("-date", "-created_at")[:_RECENT_ENTRIES]
    )
    checks = list(
        TrainingCheck.objects.filter(student=student)
        .select_related("stage", "aircraft_type")
        .order_by("-performed_on", "-created_at")[:_RECENT_CHECKS]
    )
    if not entries and not checks:
        raise FlightAIRefused(
            "There is no flight history for this pilot yet — a briefing needs "
            "logged flights or checks to ground on.",
            code="empty_record",
        )

    lines = [
        f"TOTAL HOURS: {hours['total']['hours']} "
        f"(flight {hours['by_kind']['flight']['hours']}, "
        f"simulator {hours['by_kind']['simulator']['hours']}; "
        f"night {hours['by_time_of_day']['night']['hours']}, "
        f"IMC {hours['by_conditions']['imc']['hours']})"
    ]

    if entries:
        lines.append("RECENT FLIGHT LOG ENTRIES (newest first):")
        for e in entries:
            stage = f" · stage {e.stage.code}" if e.stage else ""
            lines.append(
                f"- {e.date} · {e.aircraft_type.code} · {e.kind} · "
                f"{e.duration_minutes} min · {e.role} · {e.time_of_day} · "
                f"{e.conditions}{stage}"
                + (f" · scenario: {e.scenario}" if e.scenario else "")
                + (f" · remarks: {e.remarks}" if e.remarks else "")
            )
    if checks:
        lines.append("RECENT TRAINING CHECKS (newest first):")
        for c in checks:
            stage = f" · stage {c.stage.code}" if c.stage else ""
            lines.append(
                f"- {c.performed_on} · {c.check_type}{stage} · result: "
                f"{c.result}" + (f" · remarks: {c.remarks}" if c.remarks else "")
            )
    return "\n".join(lines)


def _material_for_debrief(student, entry) -> str:
    """One flown session, with enough surrounding history to read it against."""
    from aviation.services.training_record import hours_summary

    hours = hours_summary(student)
    lines = [
        "SESSION UNDER DEBRIEF:",
        f"- {entry.date} · {entry.aircraft_type.code} · {entry.kind} · "
        f"{entry.duration_minutes} min ({entry.hours} h) · role {entry.role} · "
        f"{entry.time_of_day} · {entry.conditions}"
        + (f" · stage {entry.stage.code}" if entry.stage else "")
        + (f" · scenario: {entry.scenario}" if entry.scenario else "")
        + (f" · student remarks: {entry.remarks}" if entry.remarks else ""),
        f"- signed off: {'yes' if entry.is_signed_off() else 'no'}",
        f"TOTAL HOURS AT TIME OF DEBRIEF: {hours['total']['hours']}",
    ]
    if entry.instructor_id:
        lines.append("- instructor present: yes")
    return "\n".join(lines)


def _briefing_prompt(material: str) -> str:
    return (
        "You are a flight instructor preparing a PRE-FLIGHT BRIEFING for one "
        "student pilot. Write it ONLY from the training data below; do not "
        "use general knowledge about this student. Structure it as: what the "
        "student has logged so far, what the recent checks show (including "
        "any remedial items), and what the next lesson should therefore "
        "focus on. Ground every statement in the data; if the data does not "
        "support a recommendation, say so. Do not certify or sign anything "
        "— this is preparation material, not a record entry.\n\n"
        f"TRAINING DATA\n{material}\n\nBRIEFING"
    )


def _debrief_prompt(material: str) -> str:
    return (
        "You are a flight instructor writing a POST-FLIGHT DEBRIEF of one "
        "session for one student pilot. Analyse ONLY the session data below "
        "and the summary figures given; do not invent weather, ATC events or "
        "manoeuvre outcomes that are not recorded. Structure it as: what the "
        "session covered, what the data shows about it, and two or three "
        "specific items to work on next. Ground every statement in the data; "
        "if the data does not show something, say so plainly. Do not certify "
        "or sign anything — this is analysis, not a record entry.\n\n"
        f"SESSION DATA\n{material}\n\nDEBRIEF"
    )


# ── Generation ───────────────────────────────────────────────────────────────


def generate_briefing(*, actor, student_id, model=None) -> drafts.AIContentDraft:
    """
    Draft a pre-flight briefing for one pilot from their own record.

    The result is a draft — it becomes visible to the pilot only after the
    Sprint 18 review desk approves and publishes it, and the approval cannot
    come from the person who requested it.
    """
    student = _resolve_student(actor, student_id)
    _authorise(actor, student)

    material = _material_for_briefing(student)
    return _generate_and_store(
        actor=actor,
        student=student,
        feature=BRIEFING_FEATURE,
        kind="flight_briefing",
        title_prefix="Pre-flight briefing",
        material=material,
        prompt=_briefing_prompt(material),
        model=model,
    )


def generate_debrief(*, actor, student_id, flight_log_id, model=None) -> drafts.AIContentDraft:
    """
    Draft a post-flight analysis of one specific logged session.

    The entry must exist *and* belong to the named student — a debrief of
    someone else's entry under this student's name would ground the analysis
    in a flight the student never flew.
    """
    from aviation.models import FlightLogEntry

    student = _resolve_student(actor, student_id)
    _authorise(actor, student)

    try:
        entry = FlightLogEntry.objects.select_related(
            "aircraft_type",
            "stage",
            "instructor",
        ).get(pk=int(flight_log_id), student=student)
    except (FlightLogEntry.DoesNotExist, ValueError, TypeError):
        raise FlightAIRefused(
            "That flight log entry does not exist for this student.",
            code="no_flight_log",
            status=404,
        ) from None

    material = _material_for_debrief(student, entry)
    return _generate_and_store(
        actor=actor,
        student=student,
        feature=DEBRIEF_FEATURE,
        kind="flight_debrief",
        title_prefix=f"Flight debrief {entry.date}",
        material=material,
        prompt=_debrief_prompt(material),
        model=model,
        flight_log=entry,
    )


def _generate_and_store(
    *,
    actor,
    student,
    feature: str,
    kind: str,
    title_prefix: str,
    material: str,
    prompt: str,
    model=None,
    flight_log=None,
) -> drafts.AIContentDraft:
    """
    The shared last mile: redact, spend, store, audit.

    Redaction before the provider call, exactly as :mod:`ai.tutor` orders it.
    The stored ``body`` carries only the generated text and the redaction
    count — the material itself is reconstructible from the record, and
    keeping a copy of it in the draft would duplicate data the record owns.
    """
    from .hardening import redact_pii

    redaction = redact_pii(material)

    try:
        result = ops.generate(
            feature=feature,
            prompt=prompt,
            input_content=redaction.text,
            context={"actor": actor, "feature": feature},
            actor=actor,
            model=model,
        )
    except ops.AIRefused as exc:
        # Budget exhaustion and a dead route chain are different facts, and
        # the caller needs to know which one it is (raise a limit vs. wait).
        if exc.code == "budget_exceeded":
            raise FlightAIRefused(
                exc.detail,
                code="budget_exceeded",
                status=409,
                remediation=exc.remediation,
            ) from None
        raise FlightAIRefused(
            exc.detail,
            code=exc.code,
            status=503,
            remediation=exc.remediation,
        ) from None

    target = {"student_id": student.pk}
    if flight_log is not None:
        target["flight_log_id"] = flight_log.pk

    with transaction.atomic():
        draft = drafts.create_draft(
            kind=kind,
            feature=feature,
            title=f"{title_prefix} — {student.pk}",
            body={
                "text": result.text,
                "model_name": result.model_name,
                "provider": result.provider,
                "degraded": result.degraded,
                "redactions": redaction.total,
            },
            actor=actor,
            target=target,
            model=result.model,
            provider=result.provider,
            model_name=result.model_name,
        )
        _audit(
            f"ai.{kind}.generated",
            draft.pk,
            actor,
            student_id=student.pk,
            feature=feature,
            flight_log_id=flight_log.pk if flight_log else None,
            degraded=result.degraded,
            redactions=redaction.total,
        )
    return draft


# ── Reads ────────────────────────────────────────────────────────────────────


def visible_documents(*, actor, student_id, kind: str) -> list:
    """
    The published briefings/debriefs for one pilot, filtered to who may read.

    A student sees their own published documents; training staff see a
    student's. The ``target`` filter is what keeps pilot A's debrief out of
    pilot B's list — kind alone is a document class, not an owner.
    """
    from ai.models import AIContentDraft

    student = _resolve_student(actor, student_id)
    _authorise(actor, student)

    return list(
        AIContentDraft.objects.filter(
            kind=kind, status="published", latest=True, target__student_id=student.pk
        )
        .select_related("requested_by", "approved_by")
        .order_by("-published_at")
    )


def _audit(action: str, target_id, actor, **metadata) -> None:
    """One audit line per AI document act. Audit failures never block the
    user — an audit outage is not the pilot's problem."""
    try:
        from core_platform.audit import AuditLogger

        AuditLogger().log(
            actor=actor,
            action=action,
            target_type="ai_flight_document",
            target_id=target_id,
            metadata=metadata,
        )
    except Exception:
        pass
