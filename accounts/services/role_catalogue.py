"""TOE seed-role catalogue (P3 D1).

Single definition shared by the ``seed_toe_roles`` management command and
the tests. The data migration (accounts 0022) duplicates these literals,
per Django's rule that migrations must not import app code; the parity
test in tests/security/test_role_model.py keeps them in step.

Permissions themselves live in ``core_platform.rbac.ROLE_PERMISSIONS`` —
this catalogue only carries display metadata for the ``accounts.Role``
rows the admin Roles panel lists.
"""
from __future__ import annotations

#: slug -> (display name, description). The eight TOE posts plus the
#: three teaching/learning roles the TOE also names, so seeding is a
#: complete "TOE roles exist" guarantee on any database.
TOE_ROLE_CATALOGUE: list[tuple[str, str, str]] = [
    ("accountable_manager", "Accountable Manager",
     "TOE: ultimate accountability for the training organisation."),
    ("head_of_training", "Head of Training",
     "TOE: responsible for all on-site training delivery."),
    ("quality_manager", "Quality Manager",
     "TOE: quality management system oversight and audits."),
    ("examination_manager", "Examination Manager",
     "TOE: responsible for examinations and assessment integrity."),
    ("chief_instructor", "Chief Instructor",
     "TOE: teaching oversight for instructors and course delivery."),
    ("assessor", "Assessor",
     "TOE: assesses learner competence against course objectives."),
    ("invigilator", "Invigilator",
     "TOE: supervises examination sittings."),
    ("auditor", "Auditor",
     "TOE: independent internal/external quality audits."),
    ("instructor", "Instructor",
     "TOE: delivers training and marks learner work."),
    ("examiner", "Examiner",
     "TOE: records final examination results."),
    ("student", "Learner (Student)",
     "TOE Learner: enrolled on training courses."),
]


def seed_toe_roles() -> dict:
    """Idempotently upsert the TOE catalogue rows. Returns counts.

    Safe to run repeatedly (and after the data migration): rows are
    matched on slug, display fields refreshed, nothing duplicated and
    no user assignment is touched.
    """
    from accounts.models.role import Role

    created = updated = 0
    for slug, name, description in TOE_ROLE_CATALOGUE:
        _, was_created = Role.objects.update_or_create(
            slug=slug,
            defaults={
                "name": name,
                "description": description,
                "scope": Role.SCOPE_SYSTEM,
                "is_active": True,
            },
        )
        if was_created:
            created += 1
        else:
            updated += 1
    return {"created": created, "updated": updated,
            "total": len(TOE_ROLE_CATALOGUE)}
