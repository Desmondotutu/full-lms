"""
EASA Part-IS reference requirement catalogue (Phase 2, Sprint 11,
task 3 — "Part-IS information-security requirements mapped for aviation
organizations").

This is a **starter catalogue, not the regulation**: it is the
information-security (IS.A) series an organisation evidences, with the
common supporting series, so the compliance officer has a coverage view
from day one. Part-IS is written for operators and continuing-airworthiness
organisations; the numbering follows the published IS.A series, and the
operator is expected to extend it with the items from their own Part-IS
manual and compliance matrix.

``import_part_is`` is idempotent — it updates titles/descriptions on
re-import and never deletes an operator's additions.
"""

from __future__ import annotations

from aviation.models import ComplianceRequirement

PART_IS_REQUIREMENTS: list[dict] = [
    {
        "code": "IS.A.1.1",
        "title": "Information security policy",
        "description": "The organisation shall define and maintain an "
                       "information security policy approved by "
                       "management, covering all IS.A activities.",
        "category": "information_security",
    },
    {
        "code": "IS.A.1.2",
        "title": "Policy review",
        "description": "The information security policy shall be reviewed "
                       "at planned intervals and on significant changes.",
        "category": "information_security",
    },
    {
        "code": "IS.A.2.1",
        "title": "Information security risk assessment",
        "description": "Identify information security threats and evaluate "
                       "their likelihood and impact.",
        "category": "information_security",
    },
    {
        "code": "IS.A.2.2",
        "title": "Risk treatment plan",
        "description": "Define, implement and monitor security measures and "
                       "residual risks from the assessment.",
        "category": "information_security",
    },
    {
        "code": "IS.A.3.1",
        "title": "Asset inventory",
        "description": "Maintain an inventory of information assets and "
                       "their owners, including the training records "
                       "held by this platform.",
        "category": "information_security",
    },
    {
        "code": "IS.A.3.2",
        "title": "Access control",
        "description": "Restrict access to information assets to "
                       "authorised personnel on least-privilege grounds.",
        "category": "information_security",
    },
    {
        "code": "IS.A.4.1",
        "title": "Access to records",
        "description": "Every read of and change to a training record is "
                       "logged to an immutable audit trail.",
        "category": "information_security",
    },
    {
        "code": "IS.A.4.2",
        "title": "Record integrity",
        "description": "Records shall be tamper-evident and recoverable "
                       "from backup with a documented RPO/RTO.",
        "category": "continuity",
    },
    {
        "code": "IS.A.5.1",
        "title": "Incident handling",
        "description": "Information security events shall be reported, "
                       "triaged and recorded per the incident-response "
                       "runbook (NIST SP 800-61 aligned).",
        "category": "information_security",
    },
    {
        "code": "IS.A.5.2",
        "title": "Personnel security",
        "description": "Personnel with privileged access shall be vetted "
                       "and trained in security responsibilities.",
        "category": "information_security",
    },
    {
        "code": "IS.A.6.1",
        "title": "Training and awareness",
        "description": "Staff shall receive security awareness training, "
                       "recurrent at the interval the organisation sets.",
        "category": "training",
    },
    {
        "code": "IS.A.7.1",
        "title": "Supplier assurance",
        "description": "External providers of security-relevant services "
                       "shall be assessed and their controls monitored.",
        "category": "operations",
    },
]


def import_part_is(*, authority: str = "part_is", actor=None) -> dict:
    """Idempotently upsert the reference catalogue. Returns a summary."""
    created, updated = 0, 0
    for spec in PART_IS_REQUIREMENTS:
        _, was_created = ComplianceRequirement.objects.update_or_create(
            authority=authority,
            code=spec["code"],
            defaults={
                "title": spec["title"],
                "description": spec["description"],
                "category": spec["category"],
                "mandatory": True,
            },
        )
        if was_created:
            created += 1
        else:
            updated += 1
    if actor is not None:
        try:
            from core_platform.audit import AuditLogger

            AuditLogger().log(
                actor=actor,
                action="aviation.part_is_catalogue_imported",
                target_type="compliance_requirement",
                target_id=None,
                metadata={"created": created, "updated": updated,
                          "authority": authority},
            )
        except Exception:
            pass
    return {"created": created, "updated": updated, "total": created + updated}
