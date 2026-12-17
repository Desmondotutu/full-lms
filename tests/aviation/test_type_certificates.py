"""
Sprint 7 task 3 — aircraft type certificates gate who may act on a type.
"""

import datetime
import uuid

import pytest

from tests.aviation.test_training_programs import (
    API,
    _client,
    _user,
)


@pytest.fixture
def institution(db):
    from academic.models.institution import Institution

    return Institution.objects.create(
        name=f"Type Cert Academy {uuid.uuid4().hex[:6]}",
        short_name=f"TC{uuid.uuid4().hex[:4]}",
    )


@pytest.fixture
def c172(db, institution):
    from aviation.models import AircraftType

    return AircraftType.objects.create(
        institution=institution,
        code="C172",
        manufacturer="Cessna",
        model="172 Skyhawk",
    )


@pytest.fixture
def pilot(db):
    return _user("typepilot", "instructor")


@pytest.fixture
def coordinator(db):
    return _user("typecoord", "training_coordinator", is_staff=True)


@pytest.mark.django_db
class TestTypeCertificates:
    def test_no_certificate_is_a_refusal(self, pilot, c172):
        from aviation.services.type_certificates import can_act_on_type

        ok, reason = can_act_on_type(pilot, c172)
        assert ok is False
        assert "no certificate" in reason

    def test_valid_certificate_permits(self, pilot, c172):
        from aviation.models import AircraftTypeCertificate
        from aviation.services.type_certificates import assert_can_act_on_type

        cert = AircraftTypeCertificate.objects.create(
            pilot=pilot,
            aircraft_type=c172,
            issued_on=datetime.date(2026, 1, 1),
        )
        assert assert_can_act_on_type(pilot, c172) == cert

    def test_expired_certificate_is_no_certificate(self, pilot, c172):
        from aviation.models import AircraftTypeCertificate
        from aviation.services.type_certificates import can_act_on_type

        AircraftTypeCertificate.objects.create(
            pilot=pilot,
            aircraft_type=c172,
            issued_on=datetime.date(2024, 1, 1),
            expires_on=datetime.date(2026, 1, 1),  # past
        )
        ok, reason = can_act_on_type(pilot, c172)
        assert ok is False
        assert "expired" in reason, "a lapsed certificate must be as good as no certificate"

    def test_revoked_certificate_refuses(self, pilot, c172):
        from aviation.models import AircraftTypeCertificate
        from aviation.services.type_certificates import can_act_on_type

        AircraftTypeCertificate.objects.create(
            pilot=pilot,
            aircraft_type=c172,
            issued_on=datetime.date(2026, 1, 1),
            revoked=True,
        )
        ok, reason = can_act_on_type(pilot, c172)
        assert ok is False
        assert "revoked" in reason

    def test_future_dated_certificate_refuses(self, pilot, c172):
        from aviation.models import AircraftTypeCertificate
        from aviation.services.type_certificates import can_act_on_type

        AircraftTypeCertificate.objects.create(
            pilot=pilot,
            aircraft_type=c172,
            issued_on=datetime.date(2099, 1, 1),
        )
        ok, reason = can_act_on_type(pilot, c172)
        assert ok is False
        assert "not valid until" in reason

    def test_can_act_endpoint_refusal_is_data_not_403(
        self,
        coordinator,
        pilot,
        c172,
    ):
        """A scheduling refusal is information for the dispatcher, not an
        authorization failure — 200 with can_act=false."""
        r = _client(coordinator).get(
            f"{API}/type-certificates/can_act/",
            {"pilot": pilot.id, "aircraft_type": c172.id},
        )
        assert r.status_code == 200, r.content
        assert r.data["can_act"] is False

    def test_certificate_api_validity_flag(
        self,
        coordinator,
        pilot,
        c172,
    ):
        c = _client(coordinator)
        r = c.post(
            f"{API}/type-certificates/",
            {"pilot": pilot.id, "aircraft_type": c172.id, "issued_on": "2026-01-01"},
            format="json",
        )
        assert r.status_code == 201, r.content
        assert r.data["is_valid"] is True

        # Expire-before-issue is rejected.
        r2 = c.post(
            f"{API}/type-certificates/",
            {
                "pilot": pilot.id,
                "aircraft_type": c172.id,
                "issued_on": "2026-06-01",
                "expires_on": "2026-01-01",
            },
            format="json",
        )
        assert r2.status_code == 400, r2.content

    def test_student_cannot_manage_certificates(
        self,
        db,
        c172,
        institution,
    ):
        student = _user("typestudent", "student")
        r = _client(student).post(
            f"{API}/aircraft-types/",
            {"institution": institution.id, "code": "DA42"},
            format="json",
        )
        assert r.status_code == 403
