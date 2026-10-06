"""
Sprint 24 — certificate anchoring.

``anchor_certificate`` stamps an issued certificate with a content hash so a
verifier can later prove the artefact has not changed since it was anchored.
The chains are named, not implied: ``internal_ledger`` writes the hash into
this tenant's own audit trail (the chain every deployment has), ``clr`` is
the W3C Clarification-Registry style hash enqueue for the public chain, and
``ethereum_sepolia`` is the testnet that a live operator may wire up. Until
real chain credentials are provisioned, the *ledger* chain is the one that
works end to end — the others are recorded with the same hash but are
explicitly not a trust root yet.

The hash covers everything a verifier sees on the certificate face: number,
code, holder, course, issuer, issue time and signature. Anything that
changes the artefact changes the hash, and a mismatch on verify is loud.
"""

from __future__ import annotations

import hashlib
import json
import logging

from django.db import transaction
from django.utils import timezone

logger = logging.getLogger(__name__)

#: Chains a deployment can name. ``internal_ledger`` needs no external
#: credentials — the anchor lives in the platform's own audit trail.
ANCHOR_CHAINS = ("internal_ledger", "clr", "ethereum_sepolia")

#: Chains whose third-party trust root is NOT live yet. The hash is still
#: computed and stored, but ``anchor_status`` says so plainly.
PROSPECTIVE_CHAINS = ("clr", "ethereum_sepolia")


def anchor_payload(certificate) -> dict:
    """The canonical, stable payload the hash covers."""
    run = certificate.run
    return {
        "certificate_number": certificate.certificate_number,
        "verification_code": certificate.verification_code,
        "holder": run.enrollment.student.get_full_name(),
        "course": getattr(
            run.enrollment.course_offering.course, "title", ""),
        "institution": getattr(run.institution, "name", ""),
        "issued_at": certificate.issued_at.isoformat(),
        "signature_method": certificate.signature_method,
        "signing_identity": certificate.signing_identity,
    }


def compute_anchor_hash(certificate) -> str:
    payload = json.dumps(anchor_payload(certificate),
                         sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@transaction.atomic
def anchor_certificate(certificate, *, chain: str = "internal_ledger",
                       actor=None, tx_ref: str = "") -> dict:
    """Stamp the certificate. Re-anchoring an anchored certificate is a
    refusal, not an update — a second anchor would let someone launder a
    modified artefact through the first anchor's history."""
    if chain not in ANCHOR_CHAINS:
        raise ValueError(
            f"Unknown anchor chain '{chain}'. Known: {', '.join(ANCHOR_CHAINS)}.")
    if certificate.anchor_hash:
        raise ValueError(
            "This certificate is already anchored "
            f"({certificate.anchor_chain}, {certificate.anchor_hash[:16]}…).")

    certificate.anchor_hash = compute_anchor_hash(certificate)
    certificate.anchor_chain = chain
    certificate.anchored_at = timezone.now()
    certificate.anchor_tx_ref = tx_ref[:255]
    certificate.save(update_fields=[
        "anchor_hash", "anchor_chain", "anchored_at", "anchor_tx_ref"])

    from communications.models import AuditEvent
    from core_platform.audit import AuditEventSeverity, AuditLogger

    metadata = {
        "certificate_number": certificate.certificate_number,
        "chain": chain,
        "anchor_hash": certificate.anchor_hash,
        "prospective": chain in PROSPECTIVE_CHAINS,
    }
    if actor is None:
        # Same nullable-actor path as the connectors: an anchor written by
        # the system must still be on the trail, not dropped for lack of a
        # user to blame.
        AuditEvent.objects.create(
            actor=None, actor_email="system@certificates",
            actor_role="system", action="certificate.anchored",
            target_type="aviation_certificate",
            target_id=str(certificate.pk),
            severity=AuditEventSeverity.INFO, metadata=metadata)
    else:
        AuditLogger().log(
            actor=actor,
            action="certificate.anchored",
            target_type="aviation_certificate",
            target_id=certificate.pk,
            severity=AuditEventSeverity.INFO,
            metadata=metadata,
        )
    return anchor_status(certificate)


def anchor_status(certificate) -> dict:
    """What the verify endpoint reports. ``valid`` is a re-computation, so
    a tampered certificate surface shows up as a mismatch even when the
    stored anchor row is untouched."""
    if not certificate.anchor_hash:
        return {"anchored": False}
    current = compute_anchor_hash(certificate)
    return {
        "anchored": True,
        "chain": certificate.anchor_chain,
        "trust_root_live": certificate.anchor_chain not in PROSPECTIVE_CHAINS,
        "anchored_at": certificate.anchored_at.isoformat()
        if certificate.anchored_at else None,
        # The full hash is on the anchored artefact itself; a verifier
        # holding the document compares it. The endpoint shows the prefix —
        # enough to match by eye, not a hash to be replayed.
        "anchor_hash_prefix": certificate.anchor_hash[:16],
        "hash_matches": current == certificate.anchor_hash,
    }
