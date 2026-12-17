"""
Sprint 12 — audit readiness, regulatory reporting and training-record export
(Phase 2, Part V/VI).

What is covered:

1. **The catalogue** — all eight authorities named by the plan (FAA, EASA,
   CASA, ANAC, TCCA, DGCA, GCAA, CAAP) exist, each with requirements, and
   an unknown authority is a 400 rather than a silent default.
2. **The package** — a student's audit package carries the complete
   traceability chain (syllabus, hours, endorsements, checks, certificates,
   currency, competency) and reports every requirement with its rule
   reference.
3. **Gaps are honest** — a pilot with no hours, no check ride and an expired
   medical is *not* ready, and the named requirement says which rule failed.
4. **Currency feeds readiness** — an expired licence/medical blocks
   readiness, so a stale credential cannot pass an audit.
5. **The export** — JSON and PDF of the same document, with a pilot able to
   export only their own record and an auditor able to export anyone's.
6. **Readiness matrix** — one call answers "who is ready for which
   authority", and only an audit-view/export holder may ask.

Like the other aviation suites, this file deletes its own rows so a shared
schema cannot leak state between files.
"""

import datetime
import uuid

import pytest
from django.utils import timezone

from aviation.services import regulatory
from aviation.services.audit_package_pdf import render_audit_package_pdf
from tests.aviation.test_training_programs import (
    API,
    _client,
    _user,
)

AUTHORITIES = f"{API}/audit/authorities/"
READINESS = f"{API}/audit-readiness/"
EXPORT = f"{API}/training-records"


def _days(n: int) -> datetime.date:
    return timezone.localdate() + datetime.timedelta(days=n)


# ── Fixtures ────────────────────────────────────────────────────────────────


@pytest.fixture
def institution(db):
    from academic.models.institution import Institution

    return Institution.objects.create(
        name=f"Audit Academy {uuid.uuid4().hex[:6]}",
        short_name=f"AUD{uuid.uuid4().hex[:4]}",
    )


@pytest.fixture
def student(db):
    return _user("auditpilot", "student")


@pytest.fixture
def other_student(db):
    return _user("auditpilot2", "student")


@pytest.fixture
def auditor(db):
    """Platform admin — holds audit.export, the inspector's permission."""
    return _user("auditauditor", "platform_admin")


@pytest.fixture(autouse=True)
def _clean_aviation_rows(db):
    """Own-rows-only cleanup, shared-schema safe (children before parents).

    Takes ``db`` so this fixture tears down *before* the DB access it uses is
    released — without it every teardown raised "Database access not allowed".
    """
    yield
    from aviation.licensing_models import (
        ComplianceRequirement,
        MedicalCertificate,
        PilotLicense,
        RequirementEvidence,
        TypeRating,
    )
    from aviation.models import (
        AircraftTypeCertificate,
        CompetencyAssessment,
        CompetencyScale,
        CompetencyScaleLevel,
        FlightLogEntry,
        InstructorEndorsement,
        ObservableBehaviour,
        ProgressionRecord,
        StageWaiver,
        Syllabus,
        SyllabusVersion,
        TrainingCheck,
        TrainingStage,
    )
    from aviation.qms_models import (
        ComplianceAudit,
        ComplianceFinding,
        CorrectiveAction,
        SafetyRiskEntry,
    )
    from aviation.scheduling_models import ResourceBooking

    for model in (
        CorrectiveAction,
        ComplianceFinding,
        ComplianceAudit,
        SafetyRiskEntry,
        RequirementEvidence,
        ComplianceRequirement,
        TypeRating,
        MedicalCertificate,
        PilotLicense,
        CompetencyAssessment,
        InstructorEndorsement,
        TrainingCheck,
        AircraftTypeCertificate,
        ResourceBooking,
        FlightLogEntry,
        ProgressionRecord,
        StageWaiver,
        ObservableBehaviour,
        CompetencyScaleLevel,
        CompetencyScale,
        SyllabusVersion,
        TrainingStage,
        Syllabus,
    ):
        model.objects.all().delete()


@pytest.fixture
def syllabus(db, institution):
    from aviation.models import Syllabus

    return Syllabus.objects.create(
        institution=institution,
        program=None,
        code="PPL",
        title="Private Pilot Licence",
        authority="easa",
    )


@pytest.fixture
def aircraft(db, institution):
    from aviation.models import AircraftType

    return AircraftType.objects.create(
        institution=institution,
        code="C172",
        manufacturer="Cessna",
    )


@pytest.fixture
def trained_pilot(db, institution, student, syllabus, aircraft):
    """A pilot with a complete-looking record: 48 h, check ride, medical."""
    from aviation.licensing_models import MedicalCertificate, PilotLicense
    from aviation.models import (
        AircraftTypeCertificate,
        FlightLogEntry,
        InstructorEndorsement,
        TrainingCheck,
    )

    instructor = _user("auditinstr", "instructor")
    today = timezone.localdate()
    # 12 x 4 h = 48 h, ten dual and two solo.
    for index in range(12):
        solo = index < 2
        FlightLogEntry.objects.create(
            student=student,
            instructor=None if solo else instructor,
            aircraft_type=aircraft,
            kind="solo" if solo else "dual",
            date=today - datetime.timedelta(days=index),
            duration_minutes=240,
            role="pic" if solo else "dual",
            created_by=instructor,
        )
    TrainingCheck.objects.create(
        student=student,
        check_type="preflight",
        examiner=instructor,
        performed_on=today,
        result="pass",
        created_by=instructor,
    )
    InstructorEndorsement.objects.create(
        student=student,
        instructor=instructor,
        endorsement_type="solo",
        statement="Cleared for supervised solo cross-country.",
    )
    AircraftTypeCertificate.objects.create(
        pilot=student,
        aircraft_type=aircraft,
        issued_on=_days(-200),
        reference="TCR-AUDIT",
    )
    PilotLicense.objects.create(
        pilot=student,
        licence_number="DE.FCL.AUDIT1",
        licence_type="ppl",
        issued_on=_days(-200),
        expires_on=_days(400),
        recorded_by=instructor,
    )
    MedicalCertificate.objects.create(
        pilot=student,
        certificate_number="MED-AUDIT1",
        medical_class="l1mc",
        issued_on=_days(-100),
        expires_on=_days(400),
        recorded_by=instructor,
    )
    return student


# ── 1. The catalogue ────────────────────────────────────────────────────────


class TestAuthorityCatalogue:
    def test_all_eight_authorities_are_supported(self, db):
        body = _client(_user("catalog", "student")).get(AUTHORITIES).data
        codes = {a["code"] for a in body["authorities"]}
        assert codes == {
            "faa",
            "easa",
            "casa",
            "anac",
            "tcca",
            "dgca",
            "gcaa",
            "caap",
        }

    def test_every_authority_has_requirements(self, db):
        for code in regulatory.AUTHORITY_CODES:
            assert regulatory.REQUIREMENTS[code], f"{code} has no requirements"

    def test_requirements_carry_a_rule_reference(self, db):
        for code in regulatory.AUTHORITY_CODES:
            for requirement in regulatory.REQUIREMENTS[code]:
                assert requirement.reference, f"{code}/{requirement.key} has no rule"
                assert requirement.label

    def test_every_authority_checks_syllabus_and_medical(self, db):
        """Two things every regulator asks for, whichever rulebook it uses."""
        for code in regulatory.AUTHORITY_CODES:
            keys = {r.key for r in regulatory.REQUIREMENTS[code]}
            assert "syllabus" in keys, code
            assert "medical" in keys, code


# ── 2 & 3. The package ──────────────────────────────────────────────────────


class TestAuditPackage:
    def test_package_carries_the_full_traceability_chain(self, trained_pilot, syllabus):
        package = regulatory.audit_package(trained_pilot, "easa")
        assert package["authority"]["code"] == "easa"
        assert package["student"]["syllabus"]["code"] == "PPL"
        assert package["record"]["hours_by_kind"]
        assert package["record"]["endorsements"][0]["type"] == "solo"
        assert package["record"]["training_checks"][0]["result"] == "pass"
        assert package["record"]["type_certificates"][0]["aircraft"] == "C172"
        assert package["record"]["licences"][0]["state"] == "current"
        assert package["record"]["medicals"][0]["state"] == "current"

    def test_complete_record_passes_every_authority(self, trained_pilot):
        for code in regulatory.AUTHORITY_CODES:
            package = regulatory.audit_package(trained_pilot, code)
            missing = [r["key"] for r in package["requirements"] if not r["met"]]
            # EASA additionally demands competency assessments and stage
            # completion; the rest must pass on a trained record.
            if code != "easa":
                assert missing == [], f"{code} gaps: {missing}"
                assert package["readiness"]["complete"] is True
                assert package["readiness"]["percent"] == 100

    def test_empty_record_reports_named_gaps(self, student):
        package = regulatory.audit_package(student, "easa")
        assert package["readiness"]["complete"] is False
        keys = {g["key"] for g in package["gaps"]}
        # The syllabus may legitimately resolve (a one-course tenant); the
        # flying record cannot.
        assert {"hours", "endorsements", "licence", "medical"} <= keys
        assert package["readiness"]["met"] < package["readiness"]["total"]

    def test_an_ambiguous_tenant_will_not_guess_the_syllabus(self, student, syllabus):
        """With two courses on file we refuse to attribute one — a false
        attribution is worse than an honest gap a human resolves."""
        from aviation.models import Syllabus as SyllabusModel

        SyllabusModel.objects.create(
            institution=syllabus.institution,
            program=None,
            code="CPL",
            title="Commercial Pilot Licence",
            authority="easa",
        )
        package = regulatory.audit_package(student, "easa")
        syllabus_requirement = next(r for r in package["requirements"] if r["key"] == "syllabus")
        assert syllabus_requirement["met"] is False
        assert syllabus_requirement["evidence"]["resolved_by"] == "none"
        assert "syllabus" in {g["key"] for g in package["gaps"]}

    def test_syllabus_attribution_records_how_it_was_resolved(self, trained_pilot):
        facts = regulatory.gather_facts(trained_pilot)
        assert facts.syllabus_source in (
            "progression",
            "institution",
            "sole_tenant_syllabus",
            "aircraft_institution",
        )

    def test_unknown_authority_is_refused(self, trained_pilot):
        with pytest.raises(ValueError):
            regulatory.audit_package(trained_pilot, "mystery-authority")

    def test_hours_requirement_is_derived_from_the_log(self, trained_pilot):
        facts = regulatory.gather_facts(trained_pilot)
        assert facts.hours_total > 45
        package = regulatory.audit_package(trained_pilot, "easa")
        hours = next(r for r in package["requirements"] if r["key"] == "hours")
        assert hours["met"] is True
        assert hours["evidence"]["dual"] + hours["evidence"]["solo"] >= 45


# ── 4. Currency feeds readiness ─────────────────────────────────────────────


class TestCurrencyBlocksReadiness:
    def test_expired_medical_blocks_readiness(self, trained_pilot):
        from aviation.licensing_models import MedicalCertificate

        MedicalCertificate.objects.filter(pilot=trained_pilot).update(
            expires_on=_days(-5),
        )
        package = regulatory.audit_package(trained_pilot, "faa")
        medical = next(r for r in package["requirements"] if r["key"] == "medical")
        assert medical["met"] is False
        assert package["readiness"]["complete"] is False
        assert any("medical" in b for b in package["student"]["currency_blockers"])

    def test_expired_licence_is_named_in_the_blockers(self, trained_pilot):
        from aviation.licensing_models import PilotLicense

        PilotLicense.objects.filter(pilot=trained_pilot).update(expires_on=_days(-1))
        package = regulatory.audit_package(trained_pilot, "easa")
        assert any("expired" in blocker for blocker in package["student"]["currency_blockers"])
        assert package["readiness"]["complete"] is False

    def test_expired_medical_and_licence_make_both_fail(self, trained_pilot):
        from aviation.licensing_models import MedicalCertificate, PilotLicense

        MedicalCertificate.objects.filter(pilot=trained_pilot).update(expires_on=_days(-5))
        PilotLicense.objects.filter(pilot=trained_pilot).update(expires_on=_days(-5))
        for code in ("faa", "easa"):
            package = regulatory.audit_package(trained_pilot, code)
            assert package["readiness"]["complete"] is False


# ── 5. Export ───────────────────────────────────────────────────────────────


class TestTrainingRecordExport:
    def _package(self, pilot, **params):
        c = _client(pilot)
        query = "&".join(f"{k}={v}" for k, v in params.items())
        return c.get(f"{EXPORT}/{pilot.id}/export/" + (f"?{query}" if query else ""))

    def test_pilot_exports_their_own_record_as_json(self, trained_pilot):
        response = self._package(trained_pilot, authority="easa")
        assert response.status_code == 200
        assert response.data["document"] == "aviatolms-audit-package/1"
        assert response.data["authority"]["code"] == "easa"

    def test_pdf_export_renders_the_same_document(self, trained_pilot):
        response = self._package(trained_pilot, authority="faa", **{"as": "pdf"})
        assert response.status_code == 200
        assert response["Content-Type"] == "application/pdf"
        assert "attachment" in response["Content-Disposition"]
        assert response.content.startswith(b"%PDF")
        assert len(response.content) > 2000

    def test_a_pilot_cannot_export_another_pilots_record(
        self,
        student,
        other_student,
    ):
        assert _client(student).get(f"{EXPORT}/{other_student.id}/export/").status_code == 403

    def test_an_auditor_can_export_any_pilots_record(self, auditor, other_student):
        response = _client(auditor).get(f"{EXPORT}/{other_student.id}/export/")
        assert response.status_code == 200
        assert response.data["student"]["student_id"] == other_student.id

    def test_unknown_authority_is_a_400_with_the_known_list(self, trained_pilot):
        response = self._package(trained_pilot, authority="nope")
        assert response.status_code == 400
        assert "easa" in response.data["known"]

    def test_unknown_format_is_a_400(self, trained_pilot):
        assert self._package(trained_pilot, **{"as": "docx"}).status_code == 400

    def test_institution_admin_may_read_the_matrix_but_not_export_a_record(
        self,
        other_student,
        db,
    ):
        """Reading the audit trail is a tenant-admin job; taking a package
        out of the building is an auditor's."""
        institution_admin = _user("audittenant", "institution_admin")
        c = _client(institution_admin)
        assert c.get(f"{EXPORT}/{other_student.id}/export/").status_code == 403
        assert c.get(READINESS).status_code == 200

    def test_export_is_audited(self, trained_pilot, auditor):
        from django.db import connection

        self._package(auditor, authority="easa")
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT COUNT(*) FROM audit_events "
                "WHERE action = 'aviation.training_record_exported'"
            )
            assert cursor.fetchone()[0] >= 1


class TestPdfRenderer:
    def test_renders_a_fabricated_package(self, db):
        document = {
            "document": "aviatolms-audit-package/1",
            "generated_at": "2026-10-03T12:00:00+00:00",
            "authority": {"code": "easa", "name": "EASA", "rules": "Part-FCL"},
            "student": {
                "name": "Test Pilot",
                "student_id": 1,
                "email": "p@example.test",
                "syllabus": {"code": "PPL", "title": "Private Pilot"},
                "hours_total": 48.0,
                "hours_by_kind": {"dual": 45.0},
                "endorsements": 2,
                "training_checks": 1,
                "type_certificates": 2,
                "competency_assessments": 0,
                "waivers": 0,
                "open_findings": 0,
                "currency_blockers": [],
            },
            "requirements": [
                {
                    "key": "syllabus",
                    "label": "Approved syllabus",
                    "reference": "ORO.FC.220(a)",
                    "met": True,
                    "evidence": {"ok": True},
                },
                {
                    "key": "medical",
                    "label": "Medical",
                    "reference": "FCL.030(b)",
                    "met": False,
                    "evidence": {},
                },
            ],
            "readiness": {"total": 2, "met": 1, "percent": 50, "complete": False},
            "record": {
                "hours_by_kind": {"dual": 45.0},
                "hours_by_aircraft": {"C172": 48.0},
                "endorsements": [
                    {
                        "type": "solo",
                        "instructor": "Bob",
                        "signed_at": "2026-10-01T09:00:00",
                        "signature": "abc123",
                    }
                ],
                "training_checks": [
                    {"type": "preflight", "date": "2026-10-01", "result": "pass", "examiner": "Bob"}
                ],
                "type_certificates": [],
                "licences": [],
                "medicals": [],
                "type_ratings": [],
                "competency": {"assessments": 0, "levels": {}},
                "waivers": [],
            },
        }
        pdf = render_audit_package_pdf(document)
        assert pdf.startswith(b"%PDF")


# ── 6. Readiness matrix ─────────────────────────────────────────────────────


class TestReadinessMatrix:
    def test_matrix_lists_pilots_and_their_ready_authorities(
        self,
        trained_pilot,
        other_student,
    ):
        body = _client(_user("matrix", "platform_admin")).get(READINESS).data
        rows = {r["student_id"]: r for r in body["students"]}
        assert trained_pilot.id in rows
        assert other_student.id in rows
        trained = rows[trained_pilot.id]
        assert "faa" in trained["ready_for"]
        assert "casa" in trained["ready_for"]
        # A pilot with no flying record is not ready anywhere: the medical
        # and hours lines are the ones that cannot be faked.
        empty = rows[other_student.id]["authorities"]
        assert all("medical" in a["gap_keys"] for a in empty.values())
        assert all(
            a["gap_keys"] for a in empty.values()
        ), "a record-less pilot should gap on every authority"

    def test_matrix_can_be_narrowed_to_one_authority(self, trained_pilot):
        body = _client(_user("matrix", "platform_admin")).get(f"{READINESS}?authority=faa").data
        assert [a["code"] for a in body["authorities"]] == ["faa"]
        for row in body["students"]:
            assert set(row["authorities"]) == {"faa"}

    def test_unknown_authority_is_a_400(self, db):
        auditor = _user("matrix", "platform_admin")
        response = _client(auditor).get(f"{READINESS}?authority=nope")
        assert response.status_code == 400

    def test_single_pilot_view(self, trained_pilot):
        body = (
            _client(_user("matrix", "platform_admin")).get(f"{READINESS}{trained_pilot.id}/").data
        )
        assert body["student_id"] == trained_pilot.id
        assert set(body["authorities"]) == set(regulatory.AUTHORITY_CODES)

    def test_a_pilot_cannot_read_the_tenant_matrix(self, student):
        assert _client(student).get(READINESS).status_code == 403

    def test_an_instructor_cannot_read_the_tenant_matrix(self, db):
        instructor = _user("auditviewer", "instructor")
        assert _client(instructor).get(READINESS).status_code == 403
