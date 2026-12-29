"""
Sprint 18 — the human-in-the-loop engine for AI-generated content.

Every piece of AI output a student could see arrives here first as an
:class:`~ai.ops_models.AIContentDraft` and leaves only through
:func:`publish`. The lifecycle is:

    draft → in_review → approved → published
                     ↘ rejected

Three rules make this worth having rather than decorative:

**A stage is entered by performing it.** There is no PATCH on a draft. You do
not "set status to approved"; you call :func:`approve`, which checks the actor
and writes the event. A transition you can patch is a transition you can skip.

**Publication is a separate act from approval.** Same rule as Sprint 16's
certificate stages, and for the same reason: if one call could both approve and
publish, then "a human approved this before a student saw it" would be a claim
the code could not make.

**Every transition is audited, including the refused ones.** "Reviewer tried to
approve a superseded version" is a fact an auditor wants, and a refusal that
raises inside the transaction it aborts takes its own audit row with it. So —
carried forward from Sprint 16 — validation happens *outside* and
``with transaction.atomic():`` wraps only the writes.

Self-approval is allowed (Desmondo's ruling, 27 Dec 2026): the instructor who
requested a draft may approve and publish it themselves, so a solo instructor
is not blocked waiting for a colleague. The audit trail keeps it honest — the
approval event records the actor, and a self-approval is labelled as such in
the event detail rather than hidden.

The 403/409 split is Sprint 16's: **403** is about the actor (nothing they sent
will ever work), **409** is about the draft (send it again after the other side
acts).
"""

from __future__ import annotations

import difflib
import json
from typing import Any, Iterable, Optional

from django.db import transaction

from .models import AIContentDraft, AIDraftEvent


# ── Refusals ─────────────────────────────────────────────────────────────────

class AIDraftRefused(Exception):
    """
    A refusal with an HTTP meaning attached.

    ``status`` is 403 when the *actor* is the problem and 409 when the *draft*
    is, which is the same contract the certificate lifecycle and the live
    classroom both use.
    """

    def __init__(self, detail: str, *, code: str = "refused", status: int = 409,
                 remediation=None):
        super().__init__(detail)
        self.detail = detail
        self.code = code
        self.status = status
        self.remediation = remediation or {}


class AIDraftForbidden(AIDraftRefused):
    def __init__(self, detail: str, *, code: str = "forbidden", remediation=None):
        super().__init__(detail, code=code, status=403, remediation=remediation)


# ── Helpers ──────────────────────────────────────────────────────────────────

def _event(*, draft: AIContentDraft, action: str, actor=None,
           from_status: str = "", to_status: str = "", code: str = "",
           detail: str = "") -> AIDraftEvent:
    return AIDraftEvent.objects.create(
        draft=draft, action=action,
        actor=actor if getattr(actor, "pk", None) else None,
        from_status=from_status, to_status=to_status,
        code=code, detail=detail[:255], version=draft.version,
    )


def _refuse(draft: AIContentDraft, exc: AIDraftRefused, actor=None) -> None:
    """
    Record the refusal, then re-raise it.

    Written in its own transaction so the row survives whatever the caller does
    with the exception. Called *before* raising, never inside a rolled-back
    block.
    """
    with transaction.atomic():
        _event(draft=draft, action="refused", actor=actor,
               from_status=draft.status, to_status=draft.status,
               code=exc.code, detail=exc.detail)


#: Roles that oversee the whole review desk (28 Dec 2026 ruling):
#: institution/platform/AI administrators, plus any holder of
#: ``ai.audit.view`` (checked separately — a custom role can grant it).
WHOLE_DESK_ROLES = frozenset({
    "institution_admin", "platform_admin", "ai_administrator",
})

#: Teaching/oversight roles whose oversight is scoped to the draft:
#: their own drafts, plus drafts on a course offering they staff.
#: Holding one of these roles alone no longer approves a colleague's
#: draft by ID (residual RBAC gap closed 28 Dec 2026).
SCOPED_OVERSIGHT_ROLES = frozenset({
    "instructor", "chief_instructor", "chief_flight_instructor",
    "head_of_training", "examination_manager", "auditor",
})


def _is_course_staff(actor, draft: AIContentDraft) -> bool:
    """
    Is ``actor`` staff on the draft's course offering?

    Staffing is the offering's primary instructor, or a
    ``TeachingAssignment`` row on that offering carrying a non-learner
    course role — the same definition ``academic.services.course_access``
    uses for ``is_staff``, minus its institution-wide administrator
    roles (those are whole-desk here already, and the TOE oversight
    posts it treats as course-wide stay scoped for draft oversight).
    Fail-closed: a lookup error means "not staff".
    """
    offering_id = getattr(draft, "course_offering_id", None)
    if not offering_id:
        return False
    try:
        offering = draft.course_offering
        if offering is not None and offering.instructor_id == actor.pk:
            return True
        from academic.models.teaching import TeachingAssignment
        from academic.services.course_access import LEARNER_COURSE_ROLES

        return TeachingAssignment.objects.filter(
            offering_id=offering_id, user_id=actor.pk,
        ).exclude(role__in=LEARNER_COURSE_ROLES).exists()
    except Exception:  # pragma: no cover - defensive, fail closed
        return False


def _may_oversee(actor, draft: AIContentDraft) -> bool:
    """
    Who may approve, publish or reject *this* draft.

    Deliberately narrow, because approval is the act that lets AI
    output reach a student:

    * institution/platform/AI administrators and ``ai.audit.view``
      holders oversee the whole desk (28 Dec 2026 ruling);
    * instructor / chief / head-of-training / examination-manager /
      auditor oversight is scoped: only drafts they requested (the
      self-approval ruling, 27 Dec 2026 — a solo instructor is not
      blocked waiting for a colleague) and drafts whose course
      offering they staff. Knowing a colleague's draft ID is not
      enough.

    Union Rule: consult every held role, not only the primary.
    """
    if actor is None or not getattr(actor, "is_authenticated", False):
        return False
    from core_platform.rbac import (
        Permission,
        effective_system_roles,
        has_permission,
    )

    roles = set(effective_system_roles(actor))
    if roles & WHOLE_DESK_ROLES:
        return True
    if has_permission(actor, Permission.AI_AUDIT_VIEW):
        return True
    if not roles & SCOPED_OVERSIGHT_ROLES:
        return False
    if draft.requested_by_id and draft.requested_by_id == actor.pk:
        return True
    return _is_course_staff(actor, draft)


# ── Lifecycle ────────────────────────────────────────────────────────────────

def create_draft(*, kind: str, body: dict, actor=None, title: str = "",
                 feature: str = "", course_offering=None, target: dict | None = None,
                 model=None, provider: str = "", model_name: str = "") -> AIContentDraft:
    """
    Record AI output as a draft. Nothing here is visible to a student.

    ``model_name``/``provider`` are kept because they are what the
    student-facing label is built from — "drafted by Claude, approved by
    Dr Mensah" has to name the model, and a label that cannot name the model is
    not a label. They are accepted separately from ``model`` because a
    generation that failed over served from a model the caller may not hold a
    reference to, and the label must still name what actually answered.
    """
    draft = AIContentDraft.objects.create(
        kind=kind, feature=feature, title=title or "", body=body or {},
        target=target or {},
        course_offering=course_offering,
        requested_by=actor if getattr(actor, "pk", None) else None,
        model_name=model_name or getattr(model, "display_name", "") or "",
        provider_name=provider or getattr(model, "provider", "") or "",
    )
    with transaction.atomic():
        _event(draft=draft, action="created", actor=actor, to_status="draft")
    return draft


def submit_for_review(*, actor, draft: AIContentDraft) -> AIContentDraft:
    """Move a draft into review. The requester, or oversight for this draft."""
    _refuse_if(draft, actor, exc_type=AIDraftRefused)
    if draft.status != "draft":
        raise _refused(draft, "Only a fresh draft can be submitted for review.",
                       code="not_a_draft", actor=actor)

    with transaction.atomic():
        draft.status = "in_review"
        draft.save(update_fields=["status", "updated_at"])
        _event(draft=draft, action="submitted", actor=actor,
               from_status="draft", to_status="in_review")
    return draft


def revise(*, actor, draft: AIContentDraft, body: dict,
           title: str = "") -> AIContentDraft:
    """
    Create the next version. The previous row is kept and marked superseded.

    This is why ``AIContentDraft`` has a ``parent``: an approval recorded
    against version 2 must not end up blessing version 1, and a history that is
    a mutable ``body`` field cannot tell the two apart.
    """
    _refuse_if(draft, actor, exc_type=AIDraftRefused)
    if draft.status in ("published", "rejected"):
        raise _refused(draft, "A closed draft cannot be revised.",
                       code="draft_closed", actor=actor)

    with transaction.atomic():
        draft.latest = False
        draft.save(update_fields=["latest"])
        revised = AIContentDraft.objects.create(
            kind=draft.kind, feature=draft.feature,
            title=title or draft.title, body=body or {},
            target=draft.target, course_offering=draft.course_offering,
            requested_by=draft.requested_by,
            model_name=draft.model_name, provider_name=draft.provider_name,
            version=draft.version + 1, parent=draft, latest=True,
        )
        _event(draft=revised, action="revised", actor=actor,
               from_status=draft.status, to_status="revised")
    return revised


def approve(*, actor, draft: AIContentDraft) -> AIContentDraft:
    """
    Course staff sign off.

    The requester may approve their own draft (Desmondo's ruling,
    27 Dec 2026 — a solo instructor must not be blocked waiting for a
    colleague). The approval event still records who approved, and a
    self-approval is labelled in the event detail so the audit trail
    shows it plainly.

    One refusal remains deliberate: a superseded version may not be
    approved — see :func:`revise`.
    """
    if not _may_oversee(actor, draft):
        raise _refused(draft, "Only course staff may approve AI content.",
                       code="not_reviewer", status=403, actor=actor)
    if not draft.latest:
        raise _refused(draft, "This version has been superseded.",
                       code="superseded_version", actor=actor)
    if draft.status != "in_review":
        raise _refused(draft, "Only a draft in review can be approved.",
                       code="not_in_review", actor=actor)

    self_approved = bool(draft.requested_by_id
                         and draft.requested_by_id == actor.pk)
    with transaction.atomic():
        draft.status = "approved"
        draft.approved_by = actor if getattr(actor, "pk", None) else None
        draft.save(update_fields=["status", "approved_by", "updated_at"])
        _event(draft=draft, action="approved", actor=actor,
               from_status="in_review", to_status="approved",
               detail="self-approved" if self_approved else "")
    return draft


def publish(*, actor, draft: AIContentDraft) -> AIContentDraft:
    """
    The only exit to a student.

    Approval is required, the version must be current, and the AI label is
    already on the row (set in ``save()`` and never cleared).
    """
    if not _may_oversee(actor, draft):
        raise _refused(draft, "Only course staff may publish AI content.",
                       code="not_reviewer", status=403, actor=actor)
    if draft.status != "approved":
        raise _refused(draft, "Only approved content can be published. "
                              "Approval and publication are separate steps.",
                       code="not_approved", actor=actor,
                       remediation={"action": "approve"})
    if not draft.latest:
        raise _refused(draft, "This version has been superseded.",
                       code="superseded_version", actor=actor)

    # C11: publishing a course design / announcement writes the thing
    # into the course (ai.materialise). Validate outside the transaction
    # so a refusal is audited; materialise inside it so a failure rolls
    # the status flip back with the content — never one without the other.
    from . import materialise as materialise_mod

    try:
        materialise_mod.validate(draft)
    except materialise_mod.MaterialiseRefused as exc:
        raise _refused(draft, exc.detail, code=exc.code, actor=actor)

    with transaction.atomic():
        record = materialise_mod.materialise(draft=draft, actor=actor)
        draft.status = "published"
        draft.published_at = _now()
        draft.save(update_fields=["status", "published_at", "updated_at"])
        _event(draft=draft, action="published", actor=actor,
               from_status="approved", to_status="published",
               detail=(f"materialised {record['kind']}" if record else ""))
    return draft


def reject(*, actor, draft: AIContentDraft, reason: str = "") -> AIContentDraft:
    """Send a draft back. The reason is kept — a rejection without a reason is
    not reviewable by the person who has to rewrite it."""
    if not _may_oversee(actor, draft):
        raise _refused(draft, "Only course staff may reject AI content.",
                       code="not_reviewer", status=403, actor=actor)
    if draft.status not in ("draft", "in_review"):
        raise _refused(draft, "Only an unreviewed draft can be sent back.",
                       code="already_closed", actor=actor)

    with transaction.atomic():
        draft.status = "rejected"
        draft.save(update_fields=["status", "updated_at"])
        _event(draft=draft, action="rejected", actor=actor,
               from_status=draft.status, to_status="rejected", detail=reason)
    return draft


# ── Reads ────────────────────────────────────────────────────────────────────

def student_visible(kind: str = "", *, course_offering=None) -> list[AIContentDraft]:
    """
    Everything a student may see, and nothing else.

    The only read path that reaches a student. It filters on
    :meth:`AIContentDraft.visible_to_student`, so there is one rule in one
    place rather than a status check repeated per caller.
    """
    qs = AIContentDraft.objects.filter(status="published", latest=True)
    if kind:
        qs = qs.filter(kind=kind)
    if course_offering is not None:
        qs = qs.filter(course_offering=course_offering)
    return [d for d in qs if d.visible_to_student()]


def version_history(draft: AIContentDraft) -> list[AIContentDraft]:
    """
    The whole revision chain, oldest first.

    Walks **up** to the root and then **down** the children, so it answers the
    same for any version of the document. Walking up alone would return just
    one row when handed v1 of a three-version document, which reads as "nothing
    has been revised" — the opposite of the truth.
    """
    root = draft
    while root.parent_id:
        root = root.parent

    chain = [root]
    node = root
    while True:
        children = list(AIContentDraft.objects.filter(parent=node)
                        .order_by("version", "pk"))
        if not children:
            break
        chain.extend(children)
        node = children[-1]
    return chain


def latest_version(draft: AIContentDraft) -> AIContentDraft:
    """The tip of ``draft``'s chain."""
    return version_history(draft)[-1]


def diff_versions(*, first: AIContentDraft, second: AIContentDraft) -> dict:
    """
    Field-level diff between two versions of the same draft.

    The reviewer is answering "what changed since I last looked", so this
    reports changed *fields* and a unified diff of the text, not two whole
    documents side by side.
    """
    changed = [f for f in ("title", "body", "target")
               if _normalise(getattr(first, f)) != _normalise(getattr(second, f))]

    result = {
        "versions": [first.version, second.version],
        "changed": bool(changed),
        "fields_changed": changed,
    }
    if "body" in changed:
        result["text_diff"] = list(difflib.unified_diff(
            _as_text(first.body).splitlines(),
            _as_text(second.body).splitlines(),
            fromfile=f"v{first.version}", tofile=f"v{second.version}", lineterm="",
        ))
    return result


def _normalise(value: Any) -> str:
    if isinstance(value, (dict, list)):
        return json.dumps(value, sort_keys=True, default=str)
    return "" if value is None else str(value)


def _as_text(body: Any) -> str:
    if isinstance(body, dict):
        return "\n".join(f"{k}: {v}" for k, v in sorted(body.items()))
    return str(body or "")


def _now():
    from django.utils import timezone

    return timezone.now()


# ── Refusal plumbing ─────────────────────────────────────────────────────────

def _refused(draft: AIContentDraft, detail: str, *, code: str = "refused",
             status: int = 409, actor=None, remediation=None) -> AIDraftRefused:
    """
    Write the refusal row and hand back the exception to raise.

    Returning rather than raising is deliberate: the caller raises outside any
    transaction it opened, which is the only way the audit row survives.
    """
    exc = (AIDraftForbidden(detail, code=code, remediation=remediation) if status == 403
           else AIDraftRefused(detail, code=code, status=status,
                               remediation=remediation))
    _refuse(draft, exc, actor=actor)
    return exc


def _refuse_if(draft: AIContentDraft, actor, *, exc_type) -> None:
    """
    The actor gate shared by the non-oversight transitions
    (submit/revise).

    The requester may always submit or revise their own draft; anyone
    else needs oversight of *this* draft (:func:`_may_oversee`).
    Previously any authenticated user passed here and only the API's
    queryset scoping stood in the way — the engine now refuses on its
    own, with the refusal audited like every other.
    """
    if actor is None or not getattr(actor, "is_authenticated", False):
        exc = AIDraftForbidden("You must be signed in.", code="anonymous")
        _refuse(draft, exc, actor=actor)
        raise exc
    if draft.requested_by_id and draft.requested_by_id == actor.pk:
        return
    if not _may_oversee(actor, draft):
        exc = AIDraftForbidden(
            "Only the requester or course staff for this draft may do that.",
            code="not_reviewer",
        )
        _refuse(draft, exc, actor=actor)
        raise exc