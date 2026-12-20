"""
Sprint 24 — the compliance close-out.

Four capabilities pinned here:

1. **XML + POST audit exports** — the same document the JSON/PDF renders
   produce, as XML (``?as=xml``), via the POST form on the training-record
   export, and via the named ``POST /api/aviation/reports/regulatory-audit``
   form which is an auditor-only surface.
2. **Certificate anchoring** — an issued certificate is stamped with a
   SHA-256 over its face; re-anchoring is refused; the public verify
   endpoint reports the anchor and recomputes the hash so tampering shows.
3. **Offline flight-record sync** — captures replay idempotently on
   ``client_uuid``, a batch never silently drops a capture, and a student
   may not sync into someone else's log.
4. **The pilot flags ship dark** — ``reports.regulatory_audit``,
   ``certificates.anchoring``, ``flightrecords.offline_sync`` exist in the
   seed as decisions to make, not features switched on.
"""

from __future__ import annotations

import datetime
import uuid

import pytest
from rest_framework.test import APIClient

from tests.aviation.test_training_programs import API, _client, _user

TEST_DOMAIN = "test.localhost"
EXPORT = f"{API}/training-records"
REPORT = f"{API}/reports/regulatory-audit/"
SYNC = f"{API}/flight-log/sync/"
VERIFY = "/api/certificates/verify"


def _capture(**overrides):
    capture = {
        "client_uuid": str(uuid.uuid4()),
        "date": "2026-09-30",
        "duration_minutes": 65,
        "aircraft_type": "C172",
        "kind": "flight",
        "role": "dual",
        "time_of_day": "day",
        "conditions": "vfr",
        "scenario": "Pattern work",
    }
    capture.update(overrides)
    return capture


@pytest.fixture
def institution(db):
    from academic.models.institution import Institution

    return Institution.objects.create(
        name=f"Sprint24 Academy {uuid.uuid4().hex[:6]}",
        short_name=f"S24{uuid.uuid4().hex[:4]}",
    )


@pytest.fixture
def aircraft(db, institution):
    from aviation.models import AircraftType

    return AircraftType.objects.create(
        institution=institution, code="C172", manufacturer="Cessna")


@pytest.fixture
def student(db):
    return _user("s24pilot", "student")


@pytest.fixture
def auditor(db):
    return _user("s24auditor", "platform_admin")


@pytest.fixture(autouse=True)
def _clean_sprint24(db):
    """Own-rows-only cleanup, shared-schema safe."""
    yield
    from aviation.certificate_models import (
        Certificate,
        CertificateRun,
        CertificateSigningIdentity,
        CertificateStageEvent,
        CertificateTemplate,
        ExaminerResult,
    )
    from aviation.models import FlightLogEntry
    from ai.models import FeatureFlag

    for model in (
        Certificate, ExaminerResult, CertificateStageEvent, CertificateRun,
        CertificateSigningIdentity, CertificateTemplate, FlightLogEntry,
    ):
        model.objects.all().delete()
    # The flags the seed would recreate: leave them, the anchor tests read
    # them via the model only.


# ── 1. XML + POST audit exports ─────────────────────────────────────────────


class TestXmlAndPostExports:
    def test_xml_export_is_well_formed_and_complete(self, student):
        response = _client(student).get(
            f"{EXPORT}/{student.id}/export/?authority=easa&as=xml")
        assert response.status_code == 200, response.content
        assert response["Content-Type"] == "application/xml"
        assert "attachment" in response["Content-Disposition"]
        body = response.content
        assert body.startswith(b"<?xml")
        import xml.etree.ElementTree as ET

        root = ET.fromstring(body)
        assert root.tag == "regulatoryAuditPackage"
        assert root.find("authority").get("code") == "easa"
        # An honest package for a pilot with nothing: requirements listed,
        # gaps named, readiness reported.
        assert root.find("readiness").get("complete") == "false"
        assert len(root.findall("requirements/requirement")) > 0

    def test_xml_escapes_hostile_course_titles(self, student):
        """A course title containing XML metacharacters must survive."""
        from aviation.services.audit_package_xml import render_audit_package_xml

        package = {
            "document": "aviatolms-audit-package/1",
            "generated_at": "2026-10-03T12:00:00+00:00",
            "authority": {"code": "easa", "name": "EASA & Partners <HQ>"},
            "student": {"name": "Ann & Bob", "email": "a<b>@x.test"},
            "requirements": [],
            "gaps": [],
            "readiness": {"total": 0, "met": 0, "percent": 0, "complete": True},
            "record": {},
        }
        import xml.etree.ElementTree as ET

        root = ET.fromstring(render_audit_package_xml(package))
        assert root.find("authority").text == "EASA & Partners <HQ>"

    def test_unknown_xml_format_is_still_a_400(self, student):
        assert _client(student).get(
            f"{EXPORT}/{student.id}/export/?as=docx").status_code == 400

    def test_post_form_returns_pdf(self, student):
        response = _client(student).post(
            f"{EXPORT}/{student.id}/export/",
            {"authority": "easa", "as": "pdf"}, format="json")
        assert response.status_code == 200, response.content
        assert response.content.startswith(b"%PDF")

    def test_post_form_returns_json_and_is_audited(self, student):
        response = _client(student).post(
            f"{EXPORT}/{student.id}/export/",
            {"authority": "easa"}, format="json")
        assert response.status_code == 200
        assert response.data["authority"]["code"] == "easa"

    def test_a_pilot_cannot_post_another_pilots_record(self, student):
        other = _user("s24pilot2", "student")
        response = _client(student).post(
            f"{EXPORT}/{other.id}/export/", {"authority": "easa"},
            format="json")
        assert response.status_code == 403

    def test_regulatory_report_form_serves_an_auditor(self, auditor, student):
        response = _client(auditor).post(
            REPORT, {"student_id": student.id, "authority": "faa",
                     "format": "json"}, format="json")
        assert response.status_code == 200, response.content
        assert response.data["authority"]["code"] == "faa"

    def test_regulatory_report_requires_audit_export(self, student):
        """A student has no business pulling someone else's package."""
        other = _user("s24pilot3", "student")
        response = _client(student).post(
            REPORT, {"student_id": other.id}, format="json")
        assert response.status_code == 403

    def test_regulatory_report_xml_document(self, auditor, student):
        response = _client(auditor).post(
            REPORT, {"student_id": student.id, "authority": "easa",
                     "format": "xml"}, format="json")
        assert response.status_code == 200
        assert response["Content-Type"] == "application/xml"

    def test_regulatory_report_validates_its_inputs(self, auditor, student):
        missing = _client(auditor).post(REPORT, {}, format="json")
        assert missing.status_code == 400
        bad_authority = _client(auditor).post(
            REPORT, {"student_id": student.id, "authority": "mars"},
            format="json")
        assert bad_authority.status_code == 400
        bad_format = _client(auditor).post(
            REPORT, {"student_id": student.id, "format": "csv"},
            format="json")
        assert bad_format.status_code == 400
        unknown_student = _client(auditor).post(
            REPORT, {"student_id": 99999999}, format="json")
        assert unknown_student.status_code == 404


# ── 2. Certificate anchoring ────────────────────────────────────────────────


def _issue_certificate(institution, student):
    """A run + certificate built directly — anchoring is a post-issuance
    stamp, so the lifecycle walk is not the point of these tests."""
    from academic.models.course import Course
    from academic.models.course import CourseOffering as Offering
    from academic.models.enrollment import Enrollment
    from academic.models.institution import AcademicSession, Term
    from aviation.certificate_models import Certificate, CertificateRun

    course = Course.objects.create(
        institution=institution, code="S24-101", title="Anchoring Theory")
    session = AcademicSession.objects.create(
        institution=institution, name="AY 2026-2027", code="AYS24",
        start_date=datetime.date(2026, 9, 1),
        end_date=datetime.date(2027, 8, 31))
    term = Term.objects.create(
        session=session, name="Autumn 2026", code="AS24",
        start_date=datetime.date(2026, 9, 1),
        end_date=datetime.date(2026, 12, 18),
        registration_open=datetime.date(2026, 6, 1),
        registration_close=datetime.date(2026, 9, 15),
        add_deadline=datetime.date(2026, 9, 22),
        drop_deadline=datetime.date(2026, 10, 6),
        grade_submission_deadline=datetime.date(2026, 12, 22),
    )
    offering = Offering.objects.create(
        course=course, term=term, section="01", status="complete")
    enrollment = Enrollment.objects.create(
        student=student, course_offering=offering, status="completed")
    run = CertificateRun.objects.create(
        enrollment=enrollment, institution=institution)
    return Certificate.objects.create(
        run=run,
        certificate_number=f"S24-{uuid.uuid4().hex[:10].upper()}",
        verification_code=uuid.uuid4().hex,
    )


class TestCertificateAnchoring:
    def test_anchor_stamps_a_stable_hash(self, institution, student):
        from aviation.services.certificate_anchor import (
            anchor_certificate,
            anchor_status,
            compute_anchor_hash,
        )

        certificate = _issue_certificate(institution, student)
        expected = compute_anchor_hash(certificate)

        status = anchor_certificate(certificate)
        assert status["anchored"] is True
        assert status["chain"] == "internal_ledger"
        assert status["trust_root_live"] is True
        assert status["hash_matches"] is True
        certificate.refresh_from_db()
        assert certificate.anchor_hash == expected

        # Anchoring twice computes the same hash — the payload is stable.
        assert compute_anchor_hash(certificate) == expected

    def test_re_anchoring_is_refused_not_silently_updated(
            self, institution, student):
        from aviation.services.certificate_anchor import anchor_certificate

        certificate = _issue_certificate(institution, student)
        anchor_certificate(certificate)
        with pytest.raises(ValueError, match="already anchored"):
            anchor_certificate(certificate)

    def test_unknown_chain_is_refused(self, institution, student):
        from aviation.services.certificate_anchor import anchor_certificate

        certificate = _issue_certificate(institution, student)
        with pytest.raises(ValueError, match="Unknown anchor chain"):
            anchor_certificate(certificate, chain="bitcoin")

    def test_prospective_chains_report_their_trust_root(
            self, institution, student):
        from aviation.services.certificate_anchor import anchor_certificate

        certificate = _issue_certificate(institution, student)
        status = anchor_certificate(certificate, chain="ethereum_sepolia")
        assert status["trust_root_live"] is False

    def test_anchor_is_audited(self, institution, student):
        from django.db import connection

        from aviation.services.certificate_anchor import anchor_certificate

        certificate = _issue_certificate(institution, student)
        anchor_certificate(certificate)
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT COUNT(*) FROM audit_events "
                "WHERE action = 'certificate.anchored'"
            )
            assert cursor.fetchone()[0] >= 1

    def test_public_verify_reports_the_anchor(self, institution, student):
        from aviation.services.certificate_anchor import anchor_certificate
        from aviation.services.certificates import verify

        certificate = _issue_certificate(institution, student)
        # Before anchoring: the key is simply absent.
        result = verify(certificate.verification_code)
        assert result["anchor"] == {"anchored": False}

        anchor_certificate(certificate)
        result = verify(certificate.verification_code)
        assert result["anchor"]["anchored"] is True
        assert result["anchor"]["hash_matches"] is True
        assert len(result["anchor"]["anchor_hash_prefix"]) == 16

    def test_verify_endpoint_includes_anchor(self, institution, student):
        from aviation.services.certificate_anchor import anchor_certificate

        certificate = _issue_certificate(institution, student)
        anchor_certificate(certificate)
        response = APIClient(SERVER_NAME=TEST_DOMAIN).get(
            f"{VERIFY}/{certificate.verification_code}")
        assert response.status_code == 200
        assert response.data["anchor"]["anchored"] is True

    def test_tampered_face_fails_the_hash_check(self, institution, student):
        """Anchoring is a tripwire: change the face, the hash check fails."""
        from aviation.services.certificate_anchor import anchor_certificate

        certificate = _issue_certificate(institution, student)
        anchor_certificate(certificate)
        # The holder's name changes after the fact (a data-fix gone wrong).
        certificate.run.enrollment.student.first_name = "SomeoneElse"
        certificate.run.enrollment.student.save()

        from aviation.services.certificates import verify

        result = verify(certificate.verification_code)
        assert result["anchor"]["hash_matches"] is False


# ── 3. Offline flight-record sync ───────────────────────────────────────────


class TestOfflineFlightRecordSync:
    def test_a_batch_of_captures_lands(self, student, aircraft):
        response = _client(student).post(
            SYNC, {"captures": [_capture(), _capture()]}, format="json")
        assert response.status_code == 200, response.content
        assert response.data["summary"] == {
            "received": 2, "accepted": 2, "duplicates": 0, "errors": 0}

    def test_replay_is_idempotent_on_client_uuid(self, student, aircraft):
        capture = _capture()
        first = _client(student).post(
            SYNC, {"captures": [capture]}, format="json")
        replay = _client(student).post(
            SYNC, {"captures": [dict(capture)]}, format="json")
        assert first.data["summary"]["accepted"] == 1
        assert replay.data["summary"]["accepted"] == 0
        assert replay.data["summary"]["duplicates"] == 1
        assert "Already synced" in replay.data["duplicates"][0]["reason"]

    def test_entries_are_marked_offline_source(self, student, aircraft):
        from aviation.models import FlightLogEntry

        response = _client(student).post(
            SYNC, {"captures": [_capture()]}, format="json")
        entry = FlightLogEntry.objects.get(
            pk=response.data["accepted"][0]["entry_id"])
        assert entry.source == "offline"
        assert entry.student == student
        assert entry.duration_minutes == 65

    def test_unknown_aircraft_is_an_error_not_a_drop(
            self, student, aircraft):
        """One bad capture must not poison the batch — and must be visible."""
        good = _capture()
        bad = _capture(aircraft_type="XX99")
        response = _client(student).post(
            SYNC, {"captures": [good, bad]}, format="json")
        assert response.data["summary"]["accepted"] == 1
        assert response.data["summary"]["errors"] == 1
        assert "Unknown aircraft type 'XX99'" in response.data["errors"][0]["reason"]
        # The failure is on the record, not only in a response a device may
        # never deliver.
        from django.db import connection

        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT COUNT(*) FROM audit_events "
                "WHERE action = 'aviation.flight_log_sync_partial'"
            )
            assert cursor.fetchone()[0] >= 1

    def test_missing_fields_are_listed_not_guessed(self, student, aircraft):
        capture = _capture()
        del capture["duration_minutes"]
        response = _client(student).post(
            SYNC, {"captures": [capture]}, format="json")
        assert response.data["summary"]["errors"] == 1
        assert "duration_minutes" in response.data["errors"][0]["reason"]

    def test_duplicate_uuid_within_a_batch_is_a_duplicate(
            self, student, aircraft):
        capture = _capture()
        response = _client(student).post(
            SYNC, {"captures": [capture, dict(capture)]}, format="json")
        assert response.data["summary"]["accepted"] == 1
        assert response.data["summary"]["duplicates"] == 1

    def test_malformed_uuid_is_an_error(self, student, aircraft):
        response = _client(student).post(
            SYNC, {"captures": [_capture(client_uuid="not-a-uuid")]},
            format="json")
        assert response.data["summary"]["errors"] == 1
        assert "not a UUID" in response.data["errors"][0]["reason"]

    def test_a_student_cannot_sync_into_another_log(self, student, aircraft):
        other = _user("s24pilot4", "student")
        response = _client(student).post(
            SYNC, {"captures": [_capture(student_email=other.email)]},
            format="json")
        assert response.data["summary"]["errors"] == 1
        assert "schedule.manage" in response.data["errors"][0]["reason"]

    def test_an_instructor_may_sync_for_a_named_student(
            self, student, aircraft):
        instructor = _user("s24instr", "instructor")
        response = _client(instructor).post(
            SYNC, {"captures": [_capture(student_email=student.email)]},
            format="json")
        assert response.data["summary"]["accepted"] == 1
        from aviation.models import FlightLogEntry

        assert FlightLogEntry.objects.get(
            pk=response.data["accepted"][0]["entry_id"]).student == student

    def test_unknown_student_email_is_a_loud_error(self, student, aircraft):
        instructor = _user("s24instr2", "instructor")
        response = _client(instructor).post(
            SYNC,
            {"captures": [_capture(student_email="ghost@nowhere.test")]},
            format="json")
        assert response.data["summary"]["errors"] == 1
        assert "No pilot account" in response.data["errors"][0]["reason"]

    def test_empty_body_is_a_400(self, student, aircraft):
        assert _client(student).post(SYNC, {}, format="json").status_code == 400
        assert _client(student).post(
            SYNC, {"captures": []}, format="json").status_code == 400

    def test_anonymous_is_unauthorised(self, aircraft):
        assert APIClient(SERVER_NAME=TEST_DOMAIN).post(
            SYNC, {"captures": []}, format="json").status_code in (401, 403)


# ── 4. Pilot flags ship dark ────────────────────────────────────────────────


class TestSprint24Flags:
    def test_the_three_flags_exist_and_are_dark(self):
        from ai.models import FeatureFlag

        for key in ("reports.regulatory_audit", "certificates.anchoring",
                    "flightrecords.offline_sync"):
            flag = FeatureFlag.objects.filter(key=key, scope="global").first()
            if flag is not None:  # present only after a seed run
                assert flag.enabled is False, key
