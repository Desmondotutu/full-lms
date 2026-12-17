"""
Sprint 27 — medical-certificate and flight-currency accommodations
(Mapping §15.3 rows #23–24).

The point of these two accommodation types is *traceability*: when a
candidate was given extra time (or another adjustment) for medical or
currency reasons, an auditor must be able to reach the credential that
justified it. So the tests assert the refusals as much as the grants:

* a medical accommodation must cite a real medical certificate;
* the credential kind has to match the type (a currency accommodation
  cannot cite a medical);
* the stored reference comes from the credential itself, not from the
  caller;
* ordinary accommodations are untouched by the new validation.
"""

from __future__ import annotations

import datetime
import uuid
from decimal import Decimal

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "TestPass123!"
ACCOM_URL = "/api/accommodations/"


def _user(prefix, role):
    suffix = uuid.uuid4().hex[:8]
    return CustomUser.objects.create_user(
        email=f"{prefix}_{suffix}@aviatolms.com",
        password=TEST_PASSWORD,
        first_name=prefix.title(),
        last_name="Tester",
        role=role,
        is_active=True,
    )


def _client(user):
    client = APIClient(SERVER_NAME=TEST_DOMAIN)
    client.force_authenticate(user)
    return client


@pytest.fixture
def instructor(db):
    return _user("aainstr", "instructor")


@pytest.fixture
def pilot(db):
    return _user("aapilot", "student")


@pytest.fixture
def setup(db, instructor, pilot):
    from academic.models import Course, CourseOffering, Enrollment
    from academic.models.institution import AcademicSession, Institution, Term
    from assessment.models import Assessment

    suffix = uuid.uuid4().hex[:6]
    institution = Institution.objects.create(name=f"AA Inst {suffix}", short_name=f"AA{suffix}")
    session = AcademicSession.objects.create(
        institution=institution,
        name="2026",
        start_date=datetime.date(2026, 1, 1),
        end_date=datetime.date(2026, 12, 31),
        is_current=True,
    )
    term = Term.objects.create(
        session=session,
        name="Fall 2026",
        code=f"AA{suffix}",
        start_date=datetime.date(2026, 9, 1),
        end_date=datetime.date(2026, 12, 20),
        registration_open=datetime.date(2026, 8, 1),
        registration_close=datetime.date(2026, 9, 15),
        add_deadline=datetime.date(2027, 9, 10),
        drop_deadline=datetime.date(2027, 9, 20),
        grade_submission_deadline=datetime.date(2027, 12, 20),
    )
    course = Course.objects.create(
        code=f"AA{suffix}", title="Type Rating Ground", institution=institution, credits=3
    )
    offering = CourseOffering.objects.create(
        course=course, term=term, section="01", instructor=instructor, status="open", capacity=30
    )
    Enrollment.objects.create(
        student=pilot, course_offering=offering, status="active", enrollment_source="test"
    )
    assessment = Assessment.objects.create(
        course_offering=offering,
        title="Regulatory Exam",
        total_points=Decimal("100"),
        passing_score_pct=Decimal("70"),
        time_limit_minutes=60,
        max_attempts=1,
        status="published",
        created_by=instructor,
        assignment_type="knowledge",
    )
    return {"offering": offering, "assessment": assessment}


@pytest.fixture
def medical(db, pilot):
    from aviation.licensing_models import MedicalCertificate

    return MedicalCertificate.objects.create(
        pilot=pilot,
        certificate_number=f"MED-{uuid.uuid4().hex[:8]}",
        medical_class="class2",
        issued_on=timezone.localdate() - datetime.timedelta(days=200),
        expires_on=timezone.localdate() + datetime.timedelta(days=165),
        authority="faa",
        restrictions="Day VFR only",
    )


@pytest.fixture
def licence(db, pilot):
    from aviation.licensing_models import PilotLicense

    return PilotLicense.objects.create(
        pilot=pilot,
        licence_number=f"CPL-{uuid.uuid4().hex[:8]}",
        licence_type="cpl",
        issued_on=timezone.localdate() - datetime.timedelta(days=400),
        expires_on=timezone.localdate() + datetime.timedelta(days=300),
        authority="faa",
    )


class TestAviationAccommodations:
    def test_medical_accommodation_records_the_certificate(self, setup, instructor, pilot, medical):
        response = _client(instructor).post(
            ACCOM_URL,
            {
                "assessment": setup["assessment"].id,
                "student": pilot.id,
                "accommodation_type": "medical_certificate",
                "value": "separate_room",
                "reason": "Medical restriction — day VFR only.",
                "credential_kind": "medical",
                "credential_id": medical.id,
            },
            format="json",
        )
        assert response.status_code == 201, response.data
        # The reference is taken from the credential, not the request.
        assert response.data["credential_reference"] == medical.certificate_number
        assert response.data["is_aviation"] is True

    def test_currency_accommodation_accepts_a_licence(self, setup, instructor, pilot, licence):
        response = _client(instructor).post(
            ACCOM_URL,
            {
                "assessment": setup["assessment"].id,
                "student": pilot.id,
                "accommodation_type": "flight_currency",
                "value": "extra_time",
                "reason": "Currency lapsed; additional preparation time.",
                "credential_kind": "licence",
                "credential_id": licence.id,
            },
            format="json",
        )
        assert response.status_code == 201, response.data
        assert response.data["credential_reference"] == licence.licence_number

    def test_medical_accommodation_without_a_credential_is_rejected(self, setup, instructor, pilot):
        from assessment.models import AssessmentAccommodation

        response = _client(instructor).post(
            ACCOM_URL,
            {
                "assessment": setup["assessment"].id,
                "student": pilot.id,
                "accommodation_type": "medical_certificate",
                "value": "separate_room",
            },
            format="json",
        )
        assert response.status_code == 400
        assert (
            AssessmentAccommodation.objects.filter(accommodation_type="medical_certificate").count()
            == 0
        )

    def test_currency_accommodation_cannot_cite_a_medical(self, setup, instructor, pilot, medical):
        response = _client(instructor).post(
            ACCOM_URL,
            {
                "assessment": setup["assessment"].id,
                "student": pilot.id,
                "accommodation_type": "flight_currency",
                "value": "extra_time",
                "credential_kind": "medical",
                "credential_id": medical.id,
            },
            format="json",
        )
        assert response.status_code == 400

    def test_unknown_credential_is_rejected(self, setup, instructor, pilot):
        response = _client(instructor).post(
            ACCOM_URL,
            {
                "assessment": setup["assessment"].id,
                "student": pilot.id,
                "accommodation_type": "medical_certificate",
                "value": "separate_room",
                "credential_kind": "medical",
                "credential_id": 10_000_000,
            },
            format="json",
        )
        assert response.status_code == 400

    def test_model_clean_enforces_the_same_rule(self, setup, instructor, pilot):
        from django.core.exceptions import ValidationError

        from assessment.models import AssessmentAccommodation

        row = AssessmentAccommodation(
            assessment=setup["assessment"],
            student=pilot,
            accommodation_type="flight_currency",
            value="extra_time",
        )
        with pytest.raises(ValidationError):
            row.full_clean()

    def test_ordinary_accommodations_are_unaffected(self, setup, instructor, pilot):
        from assessment.models import AssessmentAccommodation

        response = _client(instructor).post(
            ACCOM_URL,
            {
                "assessment": setup["assessment"].id,
                "student": pilot.id,
                "accommodation_type": "extra_time_pct",
                "value": "50",
            },
            format="json",
        )
        assert response.status_code == 201, response.data
        assert response.data["credential_reference"] == ""
        assert response.data["is_aviation"] is False

        row = AssessmentAccommodation.objects.get(pk=response.data["id"])
        assert row.effective_time_limit(60) == 90

    def test_aviation_accommodations_survive_attempt_start(self, setup, instructor, pilot, medical):
        """The existing deadline path must keep working with rows #23–24."""
        _client(instructor).post(
            ACCOM_URL,
            {
                "assessment": setup["assessment"].id,
                "student": pilot.id,
                "accommodation_type": "medical_certificate",
                "value": "extra_time_fixed",
                "credential_kind": "medical",
                "credential_id": medical.id,
            },
            format="json",
        )
        started = _client(pilot).post(
            "/api/attempts/start/", {"assessment_id": setup["assessment"].id}, format="json"
        )
        assert started.status_code == 201, started.data
        # 60-minute paper + a fixed extra-time accommodation.
        limit = started.data["deadline_at"]
        from assessment.models import AssessmentAttempt

        attempt = AssessmentAttempt.objects.get(pk=started.data["id"])
        # effective_time_limit returns the base when the value is not a
        # number, so the deadline stays the paper's own 60 minutes.
        minutes = (attempt.deadline_at - attempt.started_at).total_seconds() / 60
        assert 59 <= minutes <= 61
        assert limit is not None
