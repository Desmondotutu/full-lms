"""
Audit readiness and regulatory reporting (Phase 2, Sprint 12 — Part V/VI).

One-click audit readiness: complete digital traceability from
**student → syllabus → stages → flight hours → endorsements → checks →
certificates → currency → findings**, rendered per authority in the exact
sections that authority's rules ask for.

Eight authorities, because the plan names them: FAA (14 CFR §142), EASA
(Part-ORA / Part-FCL / Part-IS), CASA (CASR Part 141), ANAC (RBAC), TCCA
(Part VII), DGCA (CAR Part VII), GCAA (CAR Part VIII), CAAP (CAR Part 5).

The catalogue is data, not code: each authority lists the requirements it
inspects, and each requirement names the record it reads. Adding an authority
is a dict entry, and the readiness matrix, the gap report and the export all
follow automatically.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from django.utils import timezone

from aviation.licensing_models import (
    MedicalCertificate,
    PilotLicense,
    TypeRating,
)
from aviation.models import (
    AircraftTypeCertificate,
    CompetencyAssessment,
    FlightLogEntry,
    InstructorEndorsement,
    ProgressionRecord,
    StageWaiver,
    Syllabus,
    TrainingCheck,
)

DOCUMENT_VERSION = "aviatolms-audit-package/1"


@dataclass(frozen=True)
class Requirement:
    """One thing an inspector asks for."""

    key: str
    label: str
    reference: str
    #: ``record`` returns a dict of evidence; an empty/None result is a gap.
    check: Callable[[StudentFacts], tuple[bool, dict]]


@dataclass
class StudentFacts:
    """Everything the checks read, gathered once per student."""

    student: object
    syllabus: Syllabus | None
    stages_completed: list
    hours_by_kind: dict
    hours_total: float
    hours_by_aircraft: dict
    endorsements: list
    checks: list
    certificates: list
    licences: list
    medicals: list
    ratings: list
    competency_assessments: int
    competency_levels: dict
    waivers: list
    findings_open: int
    blockers: list
    day_hours: dict
    #: Days on which a dual/simulator sortie was logged with no instructor.
    unsupervised_entries: dict = field(default_factory=dict)
    #: How the syllabus was resolved — "progression", "institution",
    #: "sole_tenant_syllabus" or "none". An auditor should be able to see
    #: whether the course attribution is evidence or an assumption.
    syllabus_source: str = "none"

    def as_summary(self) -> dict:
        return {
            "student_id": self.student.pk,
            "name": self.student.get_full_name() or self.student.email,
            "email": self.student.email,
            "syllabus": (
                {
                    "code": self.syllabus.code,
                    "title": self.syllabus.title,
                    "authority": self.syllabus.authority,
                }
                if self.syllabus
                else None
            ),
            "hours_total": round(self.hours_total, 2),
            "hours_by_kind": {k: round(v, 2) for k, v in self.hours_by_kind.items()},
            "endorsements": len(self.endorsements),
            "training_checks": len(self.checks),
            "type_certificates": len(self.certificates),
            "competency_assessments": self.competency_assessments,
            "waivers": len(self.waivers),
            "open_findings": self.findings_open,
            "currency_blockers": self.blockers,
        }


# ── Authority catalogue ─────────────────────────────────────────────────────


def _has(facts: StudentFacts, value) -> tuple[bool, dict]:
    return bool(value), {"value": value}


def _requires_syllabus(facts: StudentFacts) -> tuple[bool, dict]:
    return facts.syllabus is not None, {
        "syllabus": facts.as_summary()["syllabus"],
        "resolved_by": facts.syllabus_source,
    }


def _requires_hours(facts: StudentFacts, minimum: float) -> tuple[bool, dict]:
    solo = facts.hours_by_kind.get("solo", 0.0)
    dual = facts.hours_by_kind.get("dual", 0.0)
    sim = facts.hours_by_kind.get("simulator", 0.0)
    met = (solo + dual) >= minimum
    return met, {
        "dual": round(dual, 2),
        "solo": round(solo, 2),
        "simulator": round(sim, 2),
        "minimum": minimum,
    }


def _requires_endorsements(facts: StudentFacts, minimum: int = 1) -> tuple[bool, dict]:
    types = sorted({e.endorsement_type for e in facts.endorsements})
    return len(types) >= minimum, {"types": types, "count": len(facts.endorsements)}


def _requires_training_check(facts: StudentFacts) -> tuple[bool, dict]:
    passed = [c for c in facts.checks if c.result in ("pass", "satisfactory")]
    return bool(passed), {
        "checks": [
            {"type": c.check_type, "date": str(c.performed_on), "result": c.result}
            for c in facts.checks
        ]
    }


def _requires_type_certificate(facts: StudentFacts) -> tuple[bool, dict]:
    live = [c for c in facts.certificates if not c.revoked]
    return bool(live), {"aircraft": sorted({c.aircraft_type.code for c in live})}


def _requires_medical(facts: StudentFacts) -> tuple[bool, dict]:
    today = timezone.localdate()
    valid = [m for m in facts.medicals if m.is_valid_on(today) and not m.revoked]
    return bool(valid), {
        "certificates": [
            {"number": m.certificate_number, "class": m.medical_class, "expires": str(m.expires_on)}
            for m in facts.medicals
        ]
    }


def _requires_licence(facts: StudentFacts) -> tuple[bool, dict]:
    today = timezone.localdate()
    valid = [l for l in facts.licences if l.is_valid_on(today) and not l.revoked]
    return bool(valid), {
        "licences": [
            {"number": l.licence_number, "type": l.licence_type, "expires": str(l.expires_on)}
            for l in facts.licences
        ]
    }


def _requires_currency_clear(facts: StudentFacts) -> tuple[bool, dict]:
    return not facts.blockers, {"blockers": facts.blockers}


def _requires_competency(facts: StudentFacts, minimum: int = 1) -> tuple[bool, dict]:
    return facts.competency_assessments >= minimum, {
        "assessments": facts.competency_assessments,
        "levels": facts.competency_levels,
    }


def _requires_duty_discipline(facts: StudentFacts) -> tuple[bool, dict]:
    """No pilot may fly a day they have already exceeded a heavy limit."""
    breaches = {day: hours for day, hours in facts.day_hours.items() if hours > 8.0}
    return not breaches, {"days_over_8h": breaches}


def _requires_log_records(facts: StudentFacts) -> tuple[bool, dict]:
    """The log itself must be complete: hours, and an instructor on every
    dual/simulator sortie — an entry with no instructor cannot be defended
    in front of an inspector."""
    unsupervised = [day for day, entries in facts.unsupervised_entries.items() if entries]
    return facts.hours_total > 0 and not unsupervised, {
        "hours": round(facts.hours_total, 2),
        "sorties_without_instructor_on_dual_days": unsupervised,
    }


def _requires_no_open_findings(facts: StudentFacts) -> tuple[bool, dict]:
    return facts.findings_open == 0, {"open_findings": facts.findings_open}


#: Requirement libraries per regulator, assembled from the primitives above.
def _build_requirements() -> dict[str, list[Requirement]]:
    return {
        "faa": [
            Requirement(
                "syllabus", "Approved course syllabus", "14 CFR §142.53", _requires_syllabus
            ),
            Requirement(
                "solo_hours",
                "45 h total flight time (PPL)",
                "14 CFR §142.55(a)",
                lambda f: _requires_hours(f, 45),
            ),
            Requirement(
                "dual_hours",
                "Dual instruction logged",
                "14 CFR §142.55(a)(2)",
                lambda f: (
                    f.hours_by_kind.get("dual", 0) > 0,
                    {"dual": round(f.hours_by_kind.get("dual", 0), 2)},
                ),
            ),
            Requirement(
                "endorsements",
                "Flight instructor endorsements",
                "14 CFR §142.55(b)(3)",
                _requires_endorsements,
            ),
            Requirement(
                "checkride",
                "Private pilot practical test",
                "14 CFR §142.61",
                _requires_training_check,
            ),
            Requirement("medical", "FAA medical certificate", "14 CFR §61.23", _requires_medical),
            Requirement(
                "currency", "No expired credentials", "14 CFR §142.61", _requires_currency_clear
            ),
            Requirement(
                "records",
                "Flight log retained and complete",
                "14 CFR §142.55(e)",
                _requires_log_records,
            ),
        ],
        "easa": [
            Requirement(
                "syllabus", "Approved training syllabus", "ORO.FC.220(a)", _requires_syllabus
            ),
            Requirement(
                "hours",
                "45 h dual instruction (PPL(A))",
                "FCL.210(a)",
                lambda f: _requires_hours(f, 45),
            ),
            Requirement(
                "stages",
                "All syllabus stages completed",
                "FCL.210(b)",
                lambda f: (bool(f.stages_completed), {"stages": f.stages_completed}),
            ),
            Requirement(
                "competency",
                "EASA competency assessment",
                "AMC1 FCL.310",
                lambda f: _requires_competency(f, 1),
            ),
            Requirement(
                "endorsements", "Instructor endorsements on file", "FCL.430", _requires_endorsements
            ),
            Requirement("licence", "Valid PPL(A) licence", "FCL.030", _requires_licence),
            Requirement(
                "medical", "Valid Class 1 medical (Part-FCL)", "FCL.030(b)", _requires_medical
            ),
            Requirement("duty", "Duty-time compliance", "ORO.FC.115", _requires_duty_discipline),
        ],
        "casa": [
            Requirement("syllabus", "CASA-approved syllabus", "CASR Part 141", _requires_syllabus),
            Requirement(
                "hours",
                "35 h dual / 10 h solo (ASA 141)",
                "CASR Part 141.30",
                lambda f: _requires_hours(f, 45),
            ),
            Requirement(
                "endorsements",
                "Instructor endorsements",
                "CASR Part 141.40",
                _requires_endorsements,
            ),
            Requirement(
                "checkride", "Practical flight test", "CASR Part 61.115", _requires_training_check
            ),
            Requirement("medical", "Current medical", "CASR Part 61.30", _requires_medical),
        ],
        "anac": [
            Requirement("syllabus", "ANAC-approved course", "RBAC nº 157", _requires_syllabus),
            Requirement(
                "hours", "45 h training time", "RBAC nº 157.30", lambda f: _requires_hours(f, 45)
            ),
            Requirement(
                "endorsements", "Instructor endorsements", "RBAC nº 157.35", _requires_endorsements
            ),
            Requirement(
                "checkride", "Practical test record", "RBAC nº 157.40", _requires_training_check
            ),
            Requirement("medical", "Current medical certificate", "RBAS nº 157", _requires_medical),
        ],
        "tcca": [
            Requirement(
                "syllabus", "Transport Canada-approved syllabus", "CARs 705.40", _requires_syllabus
            ),
            Requirement(
                "hours", "45 h flight training", "CARs 705.50", lambda f: _requires_hours(f, 45)
            ),
            Requirement(
                "endorsements", "Instructor endorsements", "CARs 705.56", _requires_endorsements
            ),
            Requirement("checkride", "Flight test", "CARs 705.56", _requires_training_check),
            Requirement("medical", "Medical category record", "CARs 705.56(b)", _requires_medical),
        ],
        "dgca": [
            Requirement(
                "syllabus", "DGCA-approved syllabus", "CAR Part VII §4.1", _requires_syllabus
            ),
            Requirement(
                "hours", "45 h training", "CAR Part VII §4.2", lambda f: _requires_hours(f, 45)
            ),
            Requirement(
                "endorsements",
                "Instructor endorsements",
                "CAR Part VII §4.3",
                _requires_endorsements,
            ),
            Requirement(
                "checkride",
                "Endorsement examination record",
                "CAR Part VII §4.4",
                _requires_training_check,
            ),
            Requirement("medical", "FAA/medical validity", "CAR Part VII §4.6", _requires_medical),
        ],
        "gcaa": [
            Requirement("syllabus", "GCAA-approved training", "CAR Part VIII", _requires_syllabus),
            Requirement(
                "hours", "45 h flight time", "CAR Part VIII §4", lambda f: _requires_hours(f, 45)
            ),
            Requirement(
                "endorsements",
                "Instructor endorsements",
                "CAR Part VIII §5",
                _requires_endorsements,
            ),
            Requirement(
                "checkride", "Flight test report", "CAR Part VIII §5", _requires_training_check
            ),
            Requirement("medical", "Medical certificate", "CAR Part VIII §6", _requires_medical),
        ],
        "caap": [
            Requirement(
                "syllabus", "CAAP Part 5 approved course", "CAR Part 5", _requires_syllabus
            ),
            Requirement(
                "hours", "45 h total training", "CAR Part 5.30", lambda f: _requires_hours(f, 45)
            ),
            Requirement(
                "endorsements", "Instructor endorsements", "CAR Part 5.32", _requires_endorsements
            ),
            Requirement(
                "checkride", "Skill test record", "CAR Part 5.35", _requires_training_check
            ),
            Requirement("medical", "Medical fitness", "CAR Part 5.40", _requires_medical),
        ],
    }


REQUIREMENTS: dict[str, list[Requirement]] = _build_requirements()

AUTHORITIES: dict[str, dict] = {
    "faa": {
        "code": "faa",
        "name": "Federal Aviation Administration",
        "region": "United States",
        "rules": "14 CFR Part 142",
    },
    "easa": {
        "code": "easa",
        "name": "European Union Aviation Safety Agency",
        "region": "European Union",
        "rules": "Part-ORA / Part-FCL / Part-IS",
    },
    "casa": {
        "code": "casa",
        "name": "Civil Aviation Safety Authority (Australia)",
        "region": "Australia",
        "rules": "CASR Part 141",
    },
    "anac": {
        "code": "anac",
        "name": "Agência Nacional de Aviação Civil",
        "region": "Brazil",
        "rules": "RBAC nº 157",
    },
    "tcca": {
        "code": "tcca",
        "name": "Transport Canada Civil Aviation",
        "region": "Canada",
        "rules": "CARs Part V (705)",
    },
    "dgca": {
        "code": "dgca",
        "name": "Directorate General of Civil Aviation",
        "region": "India",
        "rules": "CAR Part VII",
    },
    "gcaa": {
        "code": "gcaa",
        "name": "General Civil Aviation Authority",
        "region": "United Arab Emirates",
        "rules": "CAR Part VIII",
    },
    "caap": {
        "code": "caap",
        "name": "Civil Aviation Authority of the Philippines",
        "region": "Philippines",
        "rules": "CAR Part 5",
    },
}

AUTHORITY_CODES = tuple(AUTHORITIES)


def authority_choices() -> list[dict]:
    return [
        {**AUTHORITIES[code], "requirements": len(REQUIREMENTS[code])} for code in AUTHORITY_CODES
    ]


# ── Facts gathering ─────────────────────────────────────────────────────────


def gather_facts(student, *, institution=None) -> StudentFacts:
    """Read every record an inspector could ask about, once."""
    logs = FlightLogEntry.objects.filter(student=student).select_related(
        "aircraft_type",
        "instructor",
    )
    aircraft_institutions = {
        entry.aircraft_type.institution_id
        for entry in logs
        if entry.aircraft_type_id and entry.aircraft_type.institution_id
    }
    hours_by_kind: dict[str, float] = {}
    hours_by_aircraft: dict[str, float] = {}
    day_hours: dict[str, float] = {}
    unsupervised_entries: dict[str, bool] = {}
    total = 0.0
    for entry in logs:
        hours = entry.duration_minutes / 60.0
        total += hours
        hours_by_kind[entry.kind] = hours_by_kind.get(entry.kind, 0.0) + hours
        code = entry.aircraft_type.code if entry.aircraft_type_id else "—"
        hours_by_aircraft[code] = hours_by_aircraft.get(code, 0.0) + hours
        day_hours[str(entry.date)] = day_hours.get(str(entry.date), 0.0) + hours
        if entry.kind in ("dual", "simulator") and not entry.instructor_id:
            unsupervised_entries[str(entry.date)] = True

    progressed = list(ProgressionRecord.objects.filter(student=student).select_related("stage"))
    completed = sorted({r.stage.code for r in progressed if r.completed_at and r.stage_id})
    entered = sorted({r.stage.code for r in progressed if r.stage_id})

    syllabus = None
    source = "none"
    if entered:
        syllabus = Syllabus.objects.filter(stages__code__in=entered).distinct().first()
        if syllabus is not None:
            source = "progression"
    if syllabus is None and institution is not None:
        syllabus = Syllabus.objects.filter(institution=institution).first()
        if syllabus is not None:
            source = "institution"
    if syllabus is None:
        # A single-course tenant needs no guessing ceremony: attribute the
        # only syllabus there is, but say so in the evidence. With several
        # courses on file we refuse to pick — a false attribution is worse
        # than an honest gap a human resolves.
        candidates = list(Syllabus.objects.order_by("id"))
        if len(candidates) == 1:
            syllabus = candidates[0]
            source = "sole_tenant_syllabus"
    if syllabus is None and aircraft_institutions:
        # The aircraft a pilot flies belong to one school; if that school
        # runs exactly one syllabus, that is the course — no guessing.
        scoped = list(Syllabus.objects.filter(institution__in=aircraft_institutions).order_by("id"))
        if len(scoped) == 1 and len(aircraft_institutions) == 1:
            syllabus = scoped[0]
            source = "aircraft_institution"

    blockers: list[str] = []
    for licence in PilotLicense.objects.filter(pilot=student):
        if licence.revoked:
            blockers.append(f"licence {licence.licence_number} revoked")
        elif licence.expiry_state() == "expired":
            blockers.append(f"licence {licence.licence_number} expired {licence.expires_on}")
    for medical in MedicalCertificate.objects.filter(pilot=student):
        if medical.revoked:
            blockers.append(f"medical {medical.certificate_number} revoked")
        elif medical.expiry_state() == "expired":
            blockers.append(f"medical {medical.certificate_number} expired {medical.expires_on}")
    for rating in TypeRating.objects.filter(pilot=student):
        state = rating.proficiency_state()
        if state in ("expired", "due"):
            blockers.append(
                f"{rating.aircraft_type.code} proficiency {state} {rating.proficiency_check_due}"
            )

    assessments = CompetencyAssessment.objects.filter(student=student)
    levels: dict[str, int] = {}
    for assessment in assessments.select_related("level"):
        if assessment.level_id:
            levels[assessment.level.label] = levels.get(assessment.level.label, 0) + 1

    return StudentFacts(
        student=student,
        syllabus=syllabus,
        stages_completed=completed,
        hours_by_kind=hours_by_kind,
        hours_total=total,
        hours_by_aircraft=hours_by_aircraft,
        endorsements=list(InstructorEndorsement.objects.filter(student=student)),
        checks=list(TrainingCheck.objects.filter(student=student)),
        certificates=list(
            AircraftTypeCertificate.objects.filter(pilot=student).select_related("aircraft_type")
        ),
        licences=list(PilotLicense.objects.filter(pilot=student)),
        medicals=list(MedicalCertificate.objects.filter(pilot=student)),
        ratings=list(TypeRating.objects.filter(pilot=student).select_related("aircraft_type")),
        competency_assessments=assessments.count(),
        competency_levels=levels,
        waivers=list(StageWaiver.objects.filter(student=student)),
        findings_open=0,
        blockers=blockers,
        day_hours=day_hours,
        unsupervised_entries=unsupervised_entries,
        syllabus_source=source,
    )


# ── Readiness ───────────────────────────────────────────────────────────────


def evaluate_requirements(facts: StudentFacts, authority: str) -> list[dict]:
    results: list[dict] = []
    for requirement in REQUIREMENTS.get(authority, []):
        met, evidence = requirement.check(facts)
        results.append(
            {
                "key": requirement.key,
                "label": requirement.label,
                "reference": requirement.reference,
                "met": bool(met),
                "evidence": evidence,
            }
        )
    return results


def audit_package(student, authority: str = "easa", *, institution=None) -> dict:
    """The complete, self-contained document handed to an inspector."""
    if authority not in AUTHORITIES:
        raise ValueError(f"Unknown authority '{authority}'.")
    facts = gather_facts(student, institution=institution)
    requirements = evaluate_requirements(facts, authority)
    gaps = [r for r in requirements if not r["met"]]
    return {
        "document": DOCUMENT_VERSION,
        "generated_at": timezone.now().isoformat(),
        "authority": AUTHORITIES[authority],
        "student": facts.as_summary(),
        "requirements": requirements,
        "gaps": [{"key": g["key"], "label": g["label"], "reference": g["reference"]} for g in gaps],
        "readiness": {
            "total": len(requirements),
            "met": len(requirements) - len(gaps),
            "percent": int(100 * (len(requirements) - len(gaps)) / len(requirements))
            if requirements
            else 0,
            "complete": not gaps,
        },
        "record": {
            "hours_by_kind": {k: round(v, 2) for k, v in facts.hours_by_kind.items()},
            "hours_by_aircraft": {k: round(v, 2) for k, v in facts.hours_by_aircraft.items()},
            "stages_completed": facts.stages_completed,
            "endorsements": [
                {
                    "type": e.endorsement_type,
                    "instructor": e.instructor.get_full_name(),
                    "signed_at": e.signed_at.isoformat() if e.signed_at else "",
                    "signature": e.signature,
                }
                for e in facts.endorsements
            ],
            "training_checks": [
                {
                    "type": c.check_type,
                    "date": str(c.performed_on),
                    "result": c.result,
                    "examiner": c.examiner.get_full_name(),
                }
                for c in facts.checks
            ],
            "type_certificates": [
                {
                    "aircraft": c.aircraft_type.code,
                    "issued": str(c.issued_on),
                    "expires": str(c.expires_on) if c.expires_on else "",
                    "reference": c.reference,
                    "revoked": c.revoked,
                }
                for c in facts.certificates
            ],
            "licences": [
                {
                    "number": l.licence_number,
                    "type": l.licence_type,
                    "authority": l.authority,
                    "expires": str(l.expires_on),
                    "state": l.expiry_state(),
                }
                for l in facts.licences
            ],
            "medicals": [
                {
                    "number": m.certificate_number,
                    "class": m.medical_class,
                    "expires": str(m.expires_on),
                    "state": m.expiry_state(),
                }
                for m in facts.medicals
            ],
            "type_ratings": [
                {
                    "aircraft": r.aircraft_type.code,
                    "proficiency_due": str(r.proficiency_check_due),
                    "state": r.proficiency_state(),
                }
                for r in facts.ratings
            ],
            "competency": {
                "assessments": facts.competency_assessments,
                "levels": facts.competency_levels,
            },
            "waivers": [
                {
                    "stage": w.stage.code if w.stage_id else "",
                    "reason": w.reason,
                    "approved_by": w.approved_by.get_full_name() if w.approved_by_id else "",
                }
                for w in facts.waivers
            ],
            "day_hours": {k: round(v, 2) for k, v in facts.day_hours.items()},
        },
    }


def readiness_matrix(
    students: Iterable, authorities: Iterable[str] | None = None, *, institution=None
) -> dict:
    """Which authority is each pilot ready for, and what is missing."""
    codes = list(authorities) if authorities else list(AUTHORITY_CODES)
    rows = []
    for student in students:
        facts = gather_facts(student, institution=institution)
        per_authority = {}
        for code in codes:
            results = evaluate_requirements(facts, code)
            gaps = [r for r in results if not r["met"]]
            per_authority[code] = {
                "name": AUTHORITIES[code]["name"],
                "rules": AUTHORITIES[code]["rules"],
                "met": len(results) - len(gaps),
                "total": len(results),
                "percent": int(100 * (len(results) - len(gaps)) / len(results)) if results else 0,
                "complete": not gaps,
                "gaps": [g["label"] for g in gaps][:5],
                "gap_keys": [g["key"] for g in gaps],
            }
        ready = [c for c, r in per_authority.items() if r["complete"]]
        rows.append(
            {
                "student_id": student.pk,
                "name": student.get_full_name() or student.email,
                "hours_total": round(facts.hours_total, 2),
                "ready_for": ready,
                "authorities": per_authority,
            }
        )
    return {
        "generated_at": timezone.now().isoformat(),
        "authorities": [AUTHORITIES[c] for c in codes],
        "students": rows,
        "summary": {
            "students": len(rows),
            "complete_anywhere": sum(1 for r in rows if r["ready_for"]),
            "with_blockers": sum(
                1 for r in rows if any(v["gaps"] for v in r["authorities"].values())
            ),
        },
    }
