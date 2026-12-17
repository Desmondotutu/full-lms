"""
Language-pack request/decision engine (§15.1 gap #1).

The rules live here, not in the views, for the same reason
``collaboration.conversations`` does: a second caller cannot grow a slightly
different rule. The rules that matter:

**Only teaching staff of the offering may request.** A language pack changes
what every learner in that offering sees, so it is course-authority, not a
personal preference (a *personal* preference is ``preferred_language`` and
needs no approval).

**A tenant admin may approve or reject — nobody else.** That is the whole
point of the gap row: the control moves from "admin-only" to
"instructor-initiated, admin-approved", and skipping the approval would
silently re-instate "admin-only".

**An admin's own request does not need approval.** The admin already holds
the authority the approval confers; forcing them to decide their own request
adds a step and nothing else. It is created approved and audited as such.
"""

from __future__ import annotations

import logging

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from accounts.models.language_pack import LanguagePackRequest
from core_platform.audit import AuditEventAction, AuditLogger

logger = logging.getLogger(__name__)


def valid_language_codes() -> set:
    from django.conf import settings

    return {code for code, _ in settings.LANGUAGES}


def is_institution_admin(user) -> bool:
    """Does ``user`` hold the institution admin role?

    Formerly ``is_institution_admin`` — the role slug was renamed from
    ``institution_admin`` (formerly ``tenant_admin``) in the single-app naming
    cleanup; callers are updated accordingly.
    """
    return bool(user and user.is_authenticated and user.role == "institution_admin")


def _is_offering_staff(user, offering) -> bool:
    from academic.services.chat_service import offering_staff_ids

    return bool(
        user and user.is_authenticated and offering and user.id in offering_staff_ids(offering)
    )


def approved_language_for(offering) -> str:
    """The offering's active language pack, or '' when none is approved."""
    row = LanguagePackRequest.objects.filter(
        offering=offering,
        status=LanguagePackRequest.Status.APPROVED,
    ).first()
    return row.language if row else ""


@transaction.atomic
def request_language_pack(
    *,
    actor,
    offering,
    language: str,
    note: str = "",
) -> LanguagePackRequest:
    """An instructor asks for a language pack on their course offering."""
    if not user_can_request(actor, offering):
        raise ValidationError(
            "Only teaching staff of this course offering may request a language pack."
        )
    language = (language or "").strip()
    if language not in valid_language_codes():
        raise ValidationError(
            f"Unsupported language. Valid: {', '.join(sorted(valid_language_codes()))}."
        )
    if LanguagePackRequest.objects.filter(
        offering=offering,
        language=language,
        status=LanguagePackRequest.Status.PENDING,
    ).exists():
        raise ValidationError("A request for this language pack is already pending approval.")
    if LanguagePackRequest.objects.filter(
        offering=offering,
        language=language,
        status=LanguagePackRequest.Status.APPROVED,
    ).exists():
        raise ValidationError("This language pack is already active on the course offering.")

    request = LanguagePackRequest.objects.create(
        offering=offering,
        requested_by=actor,
        language=language,
        note=(note or "")[:500],
    )
    if is_institution_admin(actor):
        # The admin already holds the approval authority (see module docstring).
        return approve(request.pk, actor)

    _audit(
        actor=actor,
        action=AuditEventAction.LANGUAGE_PACK_REQUESTED,
        target_type="language_pack_request",
        target_id=request.pk,
        metadata={"offering": offering.pk, "language": language},
    )
    return request


def user_can_request(user, offering) -> bool:
    return bool(
        user
        and user.is_authenticated
        and (_is_offering_staff(user, offering) or is_institution_admin(user))
    )


def pending_requests(user):
    """Requests ``user`` may act on; tenant admins see them all."""
    if is_institution_admin(user):
        return LanguagePackRequest.objects.all()
    return LanguagePackRequest.objects.filter(requested_by=user)


@transaction.atomic
def approve(pk, actor, decision_note: str = "") -> LanguagePackRequest:
    request = _pending_request(pk)
    if not is_institution_admin(actor):
        raise ValidationError("Only a tenant admin may approve language packs.")
    request.status = LanguagePackRequest.Status.APPROVED
    request.decided_by = actor
    request.decision_note = (decision_note or "")[:500]
    request.decided_at = timezone.now()
    request.save(
        update_fields=[
            "status",
            "decided_by",
            "decision_note",
            "decided_at",
            "updated_at",
        ]
    )
    _audit(
        actor=actor,
        action=AuditEventAction.LANGUAGE_PACK_APPROVED,
        target_type="language_pack_request",
        target_id=request.pk,
        metadata={"offering": request.offering_id, "language": request.language},
    )
    return request


@transaction.atomic
def reject(pk, actor, decision_note: str = "") -> LanguagePackRequest:
    request = _pending_request(pk)
    if not is_institution_admin(actor):
        raise ValidationError("Only a tenant admin may reject language packs.")
    request.status = LanguagePackRequest.Status.REJECTED
    request.decided_by = actor
    request.decision_note = (decision_note or "")[:500]
    request.decided_at = timezone.now()
    request.save(
        update_fields=[
            "status",
            "decided_by",
            "decision_note",
            "decided_at",
            "updated_at",
        ]
    )
    _audit(
        actor=actor,
        action=AuditEventAction.LANGUAGE_PACK_REJECTED,
        target_type="language_pack_request",
        target_id=request.pk,
        metadata={
            "offering": request.offering_id,
            "language": request.language,
            "note": request.decision_note,
        },
    )
    return request


def _pending_request(pk) -> LanguagePackRequest:
    request = LanguagePackRequest.objects.filter(pk=pk).first()
    if request is None:
        raise ValidationError("No such language pack request.")
    if request.status != LanguagePackRequest.Status.PENDING:
        raise ValidationError("This request has already been decided.")
    return request


def _audit(*, actor, action, target_type, target_id, metadata=None):
    try:
        AuditLogger().log(
            actor=actor,
            action=action,
            target_type=target_type,
            target_id=target_id,
            metadata=metadata or {},
        )
    except Exception:  # noqa: BLE001 - audit must not block the request
        logger.exception("Audit write failed for %s/%s", target_type, target_id)
