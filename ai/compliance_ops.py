"""
Sprint 32 — AI Regulatory Compliance Check (roadmap row #37).

A third aviation AI feature on the same rails as :mod:`ai.flight_ops`: an
AI-drafted regulatory compliance summary for one pilot, grounded in the
Sprint 8 regulatory engine (:mod:`aviation.services.regulatory`) rather than
in the raw log. The model does not evaluate the rules — ``gather_facts`` and
``evaluate_requirements`` already do that deterministically, and the AI's job
is to explain the computed result, not to reach its own verdict.

The differences from a briefing/debrief are the ones a regulator would care
about:

**The authority is a named input, not an assumption.** The tenant picks the
authority (``easa``, ``faa``, …) whose rulebook the check runs against; an
unknown code is refused before anything is gathered, because a compliance
document checked against the wrong authority is worse than no document.

**The refusal language is stronger.** A briefing must not *certify*; a
compliance summary must not *assert compliance* either. The readiness
figures in the material are computed from the record, and the prompt forbids
the model from upgrading a summary into a determination — that remains a
human decision, exactly like everything downstream of the review desk.

**The target names the authority.** The draft's ``target`` carries
``student_id`` *and* ``authority``, so a later re-check against a different
authority is a different document, and the read path can still scope a
pilot's list to that pilot alone.

Everything else is deliberately the Sprint 30 pattern, unchanged:
authorisation via :func:`aviation.services.training_record.can_view_record`,
the empty-record refusal *before* provider spend, ``redact_pii`` before the
provider call, a draft (:class:`~ai.ops_models.AIContentDraft`, kind
``compliance_check``) whose publication is owned by the Sprint 18 review
desk, and one audit line per generation that never blocks the user.
"""

from __future__ import annotations

from django.db import transaction

from . import drafts, ops

COMPLIANCE_FEATURE = "regulatory_compliance"

#: The draft kind this feature stores. Like ``flight_briefing`` it is
#: per-pilot — the ``target`` JSON carries the pilot, the review desk carries
#: the publication, and nothing here invents a second review flow.
COMPLIANCE_KIND = "compliance_check"


# ── Refusals ─────────────────────────────────────────────────────────────────


class ComplianceAIRefused(Exception):
    """
    A refusal with an HTTP meaning attached — the same body shape the flight
    and tutor features use (``code``, ``detail``, ``remediation``).

    400 — the named authority is not in the registry; 403 — the actor may not
    read this record; 404 — the named student does not exist; 409 — nothing
    to ground on, or the budget is spent; 503 — the provider chain is down
    or unrouted.
    """

    def __init__(self, detail: str, *, code: str = "refused", status: int = 409, remediation=None):
        super().__init__(detail)
        self.detail = detail
        self.code = code
        self.status = status
        self.remediation = remediation or {}


# ── Authorisation ────────────────────────────────────────────────────────────


def _authorise(actor, student) -> None:
    """The one read rule, borrowed whole from the training-record service.

    A compliance summary is read-side material about a regulated record, so
    the rule is exactly the briefing/debrief rule: a student from their own
    record, training staff from their students'. No third answer.
    """
    from aviation.services.training_record import can_view_record

    if actor is None or not getattr(actor, "is_authenticated", False):
        raise ComplianceAIRefused("You must be signed in.", code="anonymous", status=403)
    if not can_view_record(actor, student):
        raise ComplianceAIRefused(
            "You may only draft AI compliance documents from your own "
            "training record, or from a student's if you are their "
            "training staff.",
            code="not_permitted",
            status=403,
        )


def _resolve_student(actor, student_id) -> object:
    """The student whose record the compliance check runs against."""
    from accounts.models import CustomUser

    if student_id in (None, "", "me"):
        return actor
    try:
        return CustomUser.objects.get(pk=int(student_id))
    except (CustomUser.DoesNotExist, ValueError, TypeError):
        raise ComplianceAIRefused(
            "That student does not exist.", code="no_student", status=404
        ) from None


# ── Grounding material ───────────────────────────────────────────────────────

#: The record facts that count as "something to ground on". A pilot with
#: none of these has no regulatory story at any authority — the engine would
#: happily report every requirement unmet, but that summary is made of
#: absence, and the model would be paid to pad it.
_GROUNDING_FACTS = (
    "hours_total",
    "licences",
    "medicals",
    "ratings",
    "checks",
    "endorsements",
    "certificates",
    "waivers",
    "stages_completed",
)


def _material_for_compliance(student, authority: str) -> tuple[str, dict]:
    """
    The computed compliance picture for one authority, as material text.

    The regulatory engine does the evaluating — this only renders its
    output: the authority and its rulebook, each requirement with its
    met/unmet verdict and evidence, the gaps, and the readiness figures.
    Returns the material text and the readiness block (the API does not
    need it, but the prompt does not restate what the caller can read).

    A student with no record at all is refused *before* spend: an
    all-gaps summary of an empty record is a fact about absence, and
    generating prose around it invites the model to invent one.
    """
    from aviation.services.regulatory import (
        audit_package,
        gather_facts,
    )

    facts = gather_facts(student)
    if not any(getattr(facts, field) for field in _GROUNDING_FACTS):
        raise ComplianceAIRefused(
            "There is no regulatory record for this pilot yet — a "
            "compliance check needs licences, medicals, checks, "
            "endorsements or logged hours to ground on.",
            code="empty_record",
        )

    package = audit_package(student, authority)
    authority_info = package["authority"]
    readiness = package["readiness"]
    summary = package["student"]

    lines = [
        f"AUTHORITY: {authority_info['name']} "
        f"({authority_info['region']}; rules {authority_info['rules']})",
        # Hours, counts and the syllabus reference — deliberately not the
        # pilot's name or email, which ``as_summary`` carries but the
        # material does not need (the same omission the briefings make;
        # the redaction pass is the belt to this brace).
        f"PILOT RECORD SUMMARY: total hours {summary['hours_total']} "
        f"(by kind {summary['hours_by_kind']}); "
        f"endorsements {summary['endorsements']}; training checks "
        f"{summary['training_checks']}; type certificates "
        f"{summary['type_certificates']}; competency assessments "
        f"{summary['competency_assessments']}; waivers "
        f"{summary['waivers']}; currency blockers "
        f"{summary['currency_blockers'] or 'none'}",
        "SYLLABUS ATTRIBUTION: "
        + (
            f"{summary['syllabus']['code']} — "
            f"{summary['syllabus']['title']} (source: {facts.syllabus_source})"
            if summary["syllabus"]
            else f"none (source: {facts.syllabus_source})"
        ),
        f"READINESS: {readiness['met']} of {readiness['total']} requirements "
        f"met ({readiness['percent']}%)"
        + (" — all requirements met" if readiness["complete"] else ""),
        "REQUIREMENTS (rulebook verdicts, computed from the record):",
    ]
    for r in package["requirements"]:
        state = "MET" if r["met"] else "NOT MET"
        lines.append(
            f"- [{state}] {r['label']} ({r['reference']})"
            + (f" — {r['evidence']}" if r["evidence"] else "")
        )

    record = package["record"]
    if record["licences"]:
        lines.append(
            "LICENCES ON FILE: "
            + "; ".join(f"{l['type']} {l['number']} ({l['state']})" for l in record["licences"])
        )
    if record["medicals"]:
        lines.append(
            "MEDICALS ON FILE: "
            + "; ".join(
                f"class {m['class']} {m['number']} ({m['state']})" for m in record["medicals"]
            )
        )
    if record["training_checks"]:
        lines.append(
            "TRAINING CHECKS: "
            + "; ".join(
                f"{c['type']} {c['date']} → {c['result']}" for c in record["training_checks"]
            )
        )
    if record["type_ratings"]:
        lines.append(
            "TYPE RATINGS: "
            + "; ".join(f"{r['aircraft']} proficiency {r['state']}" for r in record["type_ratings"])
        )
    if record["endorsements"]:
        lines.append(
            "ENDORSEMENTS: "
            + "; ".join(f"{e['type']} signed by {e['instructor']}" for e in record["endorsements"])
        )
    if package["gaps"]:
        lines.append(
            "OPEN GAPS: " + "; ".join(f"{g['label']} ({g['reference']})" for g in package["gaps"])
        )
    if facts.blockers:
        lines.append("BLOCKERS: " + "; ".join(facts.blockers))
    return "\n".join(lines), readiness


def _compliance_prompt(material: str) -> str:
    return (
        "You are a training-organisation compliance officer preparing a "
        "REGULATORY COMPLIANCE CHECK for one student pilot. Write it ONLY "
        "from the computed data below; do not use general knowledge about "
        "this pilot or this authority's rulebook beyond the references "
        "given. Structure it as: what the requirements are and which are "
        "met, what the open gaps are with the rule references, and what "
        "would need to happen for each gap to close. The MET/NOT MET "
        "verdicts and the readiness figures are computed from the record — "
        "quote them; do not re-derive or contradict them. If the data does "
        "not show something, say so plainly. Do not certify, approve or "
        "sign anything, and do not assert that the pilot is compliant — "
        "this is a summary of computed evidence for a human reviewer, not "
        "a regulatory determination.\n\n"
        f"COMPLIANCE DATA\n{material}\n\nCOMPLIANCE CHECK"
    )


# ── Generation ───────────────────────────────────────────────────────────────


def generate_compliance_check(
    *, actor, student_id, authority: str = "easa", model=None
) -> drafts.AIContentDraft:
    """
    Draft a regulatory compliance check for one pilot against one authority.

    The result is a draft — it becomes visible to the pilot only after the
    Sprint 18 review desk approves and publishes it, and the approval cannot
    come from the person who requested it.
    """
    from aviation.services.regulatory import AUTHORITIES

    authority = (authority or "").strip().lower()
    if authority not in AUTHORITIES:
        raise ComplianceAIRefused(
            f"Unknown authority '{authority}'. Known authorities: "
            f"{', '.join(sorted(AUTHORITIES))}.",
            code="unknown_authority",
            status=400,
            remediation={
                "hint": "Pick one of the registered authorities "
                "(GET the compliance authorities list).",
            },
        )

    student = _resolve_student(actor, student_id)
    _authorise(actor, student)

    material, readiness = _material_for_compliance(student, authority)
    return _generate_and_store(
        actor=actor,
        student=student,
        feature=COMPLIANCE_FEATURE,
        kind=COMPLIANCE_KIND,
        title_prefix="Compliance check",
        authority=authority,
        material=material,
        prompt=_compliance_prompt(material),
        model=model,
    )


def _generate_and_store(
    *,
    actor,
    student,
    feature: str,
    kind: str,
    title_prefix: str,
    authority: str,
    material: str,
    prompt: str,
    model=None,
) -> drafts.AIContentDraft:
    """
    The shared last mile, in the Sprint 30 order: redact, spend, store,
    audit.

    Redaction before the provider call — a licence number in a remark is
    still PII, and the redaction pass is the same belt the briefings wear.
    The stored ``body`` carries only the generated text and the redaction
    count; the material is reconstructible from the record via
    :func:`aviation.services.regulatory.audit_package`.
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
            raise ComplianceAIRefused(
                exc.detail,
                code="budget_exceeded",
                status=409,
                remediation=exc.remediation,
            ) from None
        raise ComplianceAIRefused(
            exc.detail,
            code=exc.code,
            status=503,
            remediation=exc.remediation,
        ) from None

    target = {"student_id": student.pk, "authority": authority}

    with transaction.atomic():
        draft = drafts.create_draft(
            kind=kind,
            feature=feature,
            title=f"{title_prefix} ({authority.upper()}) — {student.pk}",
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
            authority=authority,
            degraded=result.degraded,
            redactions=redaction.total,
        )
    return draft


# ── Reads ────────────────────────────────────────────────────────────────────


def visible_documents(*, actor, student_id, kind: str = COMPLIANCE_KIND) -> list:
    """
    The published compliance checks for one pilot, filtered to who may read.

    The ``target`` filter is what keeps pilot A's checks out of pilot B's
    list — kind alone is a document class, not an owner.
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
            target_type="ai_compliance_document",
            target_id=target_id,
            metadata=metadata,
        )
    except Exception:
        pass
