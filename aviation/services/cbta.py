"""
CBTA services (Sprint 9 — Part III §3.2).

* ``import_easa_100ksa`` — the reference framework: EASA Area 100 KSA
  (knowledge/skill/attitude), shipped as data so a tenant can adopt it in
  one call and amend from there. Frameworks are versioned; importing
  activates the new version and supersedes the previous active one.
* ``create_assessment`` — the point-of-grading write, with the same
  instruction-authority rule as Sprint 8 endorsements.
* ``competency_progress`` — per-student aggregation for the dashboard:
  average level per competency, last-assessed, and the gate verdict.
* ``build_competency_report`` — the Competency Progress Report (§5.1)
  payload: grading scale + progression status in one document. JSON now;
  the PDF renderer joins in Phase 4.
"""

from django.db import transaction
from django.utils import timezone

#: System roles allowed to grade OBs (mirrors Sprint 8 signer set).
GRADER_ROLES = {
    "instructor",
    "chief_flight_instructor",
    "training_coordinator",
    "institution_admin",
    "platform_admin",
}


def may_grade(user) -> bool:
    return bool(user and user.is_authenticated and user.role in GRADER_ROLES)


# ---------------------------------------------------------------------------
# Reference framework: EASA Area 100 KSA
# ---------------------------------------------------------------------------

EASA_100KSA = {
    "code": "EASA-100KSA",
    "title": "EASA Area 100 — Knowledge, Skill & Attitude (KSA)",
    "authority": "easa",
    "description": (
        "Reference competency framework per EASA Area 100 KSA: the "
        "competencies, their observable behaviours, and the 5-level grading "
        "scale used for CBTA progression."
    ),
    "scale": {
        "code": "KSA5",
        "title": "5-level KSA grading scale",
        "levels": [
            (1, "Below standard", "Unsafe / unobservable performance."),
            (2, "Developing", "Performs with significant prompting."),
            (3, "Standard", "Meets the required performance criteria."),
            (4, "Proficient", "Consistently exceeds the standard."),
            (5, "Exemplary", "Role-model performance; can teach it."),
        ],
    },
    "competencies": [
        (
            "APP",
            "Application of Procedures",
            "s",
            [
                "APP.1a Identifies and applies published procedures.",
                "APP.1b Follows checklist discipline.",
                "APP.2 Recognises and manages procedural deviations.",
            ],
        ),
        (
            "COM",
            "Communication",
            "s",
            [
                "COM.1a Demonstrates effective verbal communication.",
                "COM.1b Uses standard phraseology.",
                "COM.2 Adapts communication to the situation.",
            ],
        ),
        (
            "WLM",
            "Leadership and Teamwork",
            "a",
            [
                "WLM.1 Understands and leads the human element.",
                "WLM.2 Understands and motivates the team.",
                "WLM.3 Works in a multi-crew environment.",
            ],
        ),
        (
            "KNO",
            "Knowledge",
            "k",
            [
                "KNO.1 Maintains theoretical knowledge to standard.",
                "KNO.2 Applies knowledge to solve problems.",
            ],
        ),
        (
            "FPA",
            "Flight Path Management — Automation",
            "s",
            [
                "FPA.1a Manages the automation.",
                "FPA.1b Monitors the flight path through the automation.",
            ],
        ),
        (
            "FPM",
            "Flight Path Management — Manual Control",
            "s",
            [
                "FPM.1 Controls the aircraft manually to the standard.",
                "FPM.2 Detects and corrects deviations promptly.",
            ],
        ),
        (
            "OPM",
            "Operator Behaviour / Professionalism",
            "a",
            [
                "OPM.1 Displays professional behaviour at all times.",
                "OPM.2 Manages personal limitations.",
            ],
        ),
        (
            "SAW",
            "Situational Awareness",
            "k",
            [
                "SAW.1 Builds and maintains situational awareness.",
                "SAW.2 Anticipates future states and threats.",
            ],
        ),
        (
            "PSD",
            "Problem Solving and Decision Making",
            "k",
            [
                "PSD.1 Identifies problems and generates options.",
                "PSD.2 Decides and acts with risk assessment.",
            ],
        ),
        (
            "UTW",
            "Workload Management",
            "a",
            [
                "UTW.1 Prioritises and manages taskload.",
                "UTW.2 Recognises and manages fatigue and stress.",
            ],
        ),
    ],
}


@transaction.atomic
def import_easa_100ksa(institution, actor, stage_gate=None) -> "object":
    """Import (or re-version) the EASA Area 100 KSA framework.

    If an active version already exists, the import creates the NEXT
    version derived from it and supersedes it — frameworks are versioned,
    never edited in place (module docstring rule).
    """
    from aviation.models import (
        Competency,
        CompetencyFramework,
        CompetencyScale,
        CompetencyScaleLevel,
        ObservableBehaviour,
    )

    spec = EASA_100KSA

    scale, _ = CompetencyScale.objects.get_or_create(
        institution=institution,
        code=spec["scale"]["code"],
        defaults={"title": spec["scale"]["title"], "is_default": True},
    )
    for value, label, description in spec["scale"]["levels"]:
        CompetencyScaleLevel.objects.get_or_create(
            scale=scale,
            value=value,
            defaults={"label": label, "description": description},
        )

    previous = CompetencyFramework.objects.filter(
        institution=institution,
        code=spec["code"],
        is_active=True,
    ).first()
    version = (previous.version + 1) if previous else 1
    if previous:
        previous.is_active = False
        previous.save(update_fields=["is_active"])

    framework = CompetencyFramework.objects.create(
        institution=institution,
        code=spec["code"],
        title=spec["title"],
        authority=spec["authority"],
        version=version,
        description=spec["description"],
        stage_gate=stage_gate,
        based_on=previous,
        is_active=True,
        created_by=actor,
    )
    for order, (code, title, cluster, obs) in enumerate(spec["competencies"], 1):
        competency = Competency.objects.create(
            framework=framework,
            code=code,
            title=title,
            cluster=cluster,
            order=order,
        )
        for ob_order, description in enumerate(obs, 1):
            ObservableBehaviour.objects.create(
                competency=competency,
                code=description.split(" ")[0],
                description=description,
                order=ob_order,
            )
    return framework


# ---------------------------------------------------------------------------
# Point-of-grading write
# ---------------------------------------------------------------------------


def create_assessment(
    student,
    observable_behaviour,
    level,
    instructor,
    flight_log=None,
    training_check=None,
    comment="",
):
    """Grade one OB — the enforced write path used by the API and admin.

    Raises ValidationError (model rules) or PermissionDenied-adjacent
    ValueError when the caller may not grade.
    """
    from aviation.models import CompetencyAssessment

    if not may_grade(instructor):
        raise ValueError(
            "Only instructors, chief flight instructors, coordinators or "
            "administrators may record competency assessments."
        )
    if student.id == instructor.id:
        raise ValueError("An instructor cannot grade themselves.")
    assessment = CompetencyAssessment(
        student=student,
        instructor=instructor,
        observable_behaviour=observable_behaviour,
        level=level,
        flight_log=flight_log,
        training_check=training_check,
        comment=comment,
    )
    assessment.full_clean()  # runs clean() incl. the scale + event rules
    assessment.save()
    return assessment


# ---------------------------------------------------------------------------
# Progress + dashboard
# ---------------------------------------------------------------------------


def competency_progress(student, framework):
    """Per-competency aggregate for one student under one framework.

    Returns a list of competency rows with the OB average (1–5) as
    ``average_level``, the per-OB last levels, and a
    ``meets_standard`` verdict (average >= 3.0 across all OBs observed).
    """
    from aviation.models import (
        CompetencyAssessment,
        ObservableBehaviour,
    )

    obs = (
        ObservableBehaviour.objects.filter(competency__framework=framework)
        .select_related("competency")
        .order_by("competency__order", "order")
    )
    rows = []
    all_levels = []
    current_competency = None
    competency_row = None

    for ob in obs:
        if current_competency != ob.competency:
            current_competency = ob.competency
            competency_row = {
                "competency": {
                    "id": ob.competency.id,
                    "code": ob.competency.code,
                    "title": ob.competency.title,
                    "cluster": ob.competency.cluster,
                },
                "average_level": None,
                "meets_standard": None,
                "behaviours": [],
            }
            rows.append(competency_row)

        latest = (
            CompetencyAssessment.objects.filter(student=student, observable_behaviour=ob)
            .order_by("-assessed_at")
            .first()
        )
        entry = {
            "observable_behaviour": {
                "id": ob.id,
                "code": ob.code,
                "description": ob.description,
            },
            "last_level": latest.level.value if latest else None,
            "last_assessed_at": (latest.assessed_at if latest else None),
            "assessment_count": CompetencyAssessment.objects.filter(
                student=student, observable_behaviour=ob
            ).count(),
        }
        competency_row["behaviours"].append(entry)
        if latest:
            all_levels.append(latest.level.value)

    for row in rows:
        levels = [b["last_level"] for b in row["behaviours"] if b["last_level"] is not None]
        if levels:
            row["average_level"] = round(sum(levels) / len(levels), 2)
            row["meets_standard"] = row["average_level"] >= 3.0

    framework_average = round(sum(all_levels) / len(all_levels), 2) if all_levels else None
    return {
        "framework": {
            "id": framework.id,
            "code": framework.code,
            "title": framework.title,
            "version": framework.version,
        },
        "competencies": rows,
        "framework_average": framework_average,
        "behaviours_observed": len(all_levels),
        "behaviours_total": sum(len(r["behaviours"]) for r in rows),
        "meets_standard": (framework_average >= 3.0 if framework_average is not None else None),
        "generated_at": timezone.now(),
    }


def build_competency_report(student, framework, viewer=None):
    """The Competency Progress Report (§5.1): grading scale + progression."""
    from aviation.models import CompetencyScale

    progress = competency_progress(student, framework)
    scale = CompetencyScale.objects.filter(institution=framework.institution, code="KSA5").first()
    report = {
        "student": {
            "id": student.id,
            "name": student.get_full_name(),
            "email": student.email,
        },
        "grading_scale": (
            {
                "code": scale.code,
                "title": scale.title,
                "levels": [{"value": lv.value, "label": lv.label} for lv in scale.levels.all()],
            }
            if scale
            else None
        ),
        "progression_status": {
            "stage_gate": (
                {"id": framework.stage_gate.id, "title": framework.stage_gate.title}
                if framework.stage_gate
                else None
            ),
            "meets_standard": progress["meets_standard"],
            "framework_average": progress["framework_average"],
        },
        "progress": progress,
        "generated_at": timezone.now(),
        "viewer": getattr(viewer, "id", None),
    }
    return report
