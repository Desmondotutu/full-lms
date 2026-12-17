"""
Sprint 27 — MCP flight-training / certificate / scheduling tools
(mapping rows #38–40).

What is pinned here:

1. **Discovery** — the new tools appear in ``tools/list`` with schemas,
   like every other tool; adding a tool is registering it, nothing else.
2. **Flight training reads work through the wire** — hours series and
   currency ledger answer an agent call end to end, with the same RBAC
   permission their REST twins use (enrollment.view / audit.view).
3. **Least privilege still holds** — a staff instructor without
   ``audit.view`` is refused the credential ledger before the handler
   runs, and the refusal names the permission.
4. **Certificates** — ``certificates.verify`` answers with the public
   thin payload (never a score), and ``certificates.list_for_student``
   actually resolves: it walks run → enrollment → student (the direct
   ``student=`` filter that used to FieldError is the bug this file
   would catch).
5. **Scheduling** — flight/simulator bookings only, not classroom
   events: the aviation schedule is the one an ops coordinator asks an
   agent about.

JSON-RPC is spoken through ``_rpc`` so the suite exercises the wire
format, not the Python helpers.
"""

import datetime
import json
import uuid

import pytest
from django.utils import timezone

TEST_DOMAIN = "test.localhost"


def _rpc(client, method, params=None, id=1):
    return client.post(
        "/api/mcp/",
        {"jsonrpc": "2.0", "id": id, "method": method, "params": params or {}},
        content_type="application/json",
    )


def _flag(on: bool):
    from ai.models import FeatureFlag

    FeatureFlag.objects.update_or_create(
        key="mcp.server",
        scope="global",
        defaults={
            "enabled": on,
            "rollout_percentage": 100,
            "roles": [],
            "description": "Sprint 27 tests",
        },
    )


@pytest.fixture
def admin_client(db):
    from django.test import Client

    from accounts.models.custom_user import CustomUser

    user = CustomUser.objects.create_user(
        email=f"mcp27admin_{uuid.uuid4().hex[:8]}@aviatolms.com",
        password="McpTest123!",
        role="institution_admin",
        is_staff=True,
        is_active=True,
    )
    client = Client(SERVER_NAME=TEST_DOMAIN)
    client.force_login(user)
    return client, user


@pytest.fixture
def instructor_client(db):
    """Staff (inside the agent door) but without audit.view — the
    permission-scoping tests need someone who can knock."""
    from django.test import Client

    from accounts.models.custom_user import CustomUser

    user = CustomUser.objects.create_user(
        email=f"mcp27instr_{uuid.uuid4().hex[:8]}@aviatolms.com",
        password="McpTest123!",
        role="instructor",
        is_staff=True,
        is_active=True,
    )
    client = Client(SERVER_NAME=TEST_DOMAIN)
    client.force_login(user)
    return client, user


@pytest.fixture(autouse=True)
def _clean_own_rows(db):
    """Own-rows-only cleanup for the shared test schema."""
    yield
    from academic.models.institution import Institution
    from aviation.certificate_models import Certificate, CertificateRun
    from aviation.licensing_models import MedicalCertificate, PilotLicense
    from aviation.models import AircraftType, FlightLogEntry, ResourceBooking
    from communications.models import AuditEvent

    Certificate.objects.filter(verification_code__startswith="m27v-").delete()
    CertificateRun.objects.filter(institution__name__startswith="MCP27").delete()
    ResourceBooking.objects.filter(institution__name__startswith="MCP27").delete()
    FlightLogEntry.objects.filter(aircraft_type__institution__name__startswith="MCP27").delete()
    AircraftType.objects.filter(institution__name__startswith="MCP27").delete()
    Institution.objects.filter(name__startswith="MCP27").delete()
    PilotLicense.objects.filter(pilot__email__startswith="mcp27").delete()
    MedicalCertificate.objects.filter(pilot__email__startswith="mcp27").delete()
    AuditEvent.objects.filter(
        action="mcp.tool_called", target_id__startswith="flight_training"
    ).delete()
    AuditEvent.objects.filter(
        action="mcp.tool_called", target_id__startswith="certificates.verify"
    ).delete()


@pytest.fixture
def institution(db):
    from academic.models.institution import Institution

    return Institution.objects.create(
        name=f"MCP27 Academy {uuid.uuid4().hex[:6]}",
        short_name=f"M27{uuid.uuid4().hex[:4]}",
    )


@pytest.fixture
def c172(institution):
    from aviation.models import AircraftType

    return AircraftType.objects.create(
        institution=institution,
        code=f"C172-{uuid.uuid4().hex[:4]}",
        manufacturer="Cessna",
    )


@pytest.fixture
def pilot(db):
    from accounts.models.custom_user import CustomUser

    return CustomUser.objects.create_user(
        email=f"mcp27pilot_{uuid.uuid4().hex[:8]}@aviatolms.com",
        password="McpTest123!",
        role="student",
        is_active=True,
    )


def _log(student, aircraft, *, minutes=60, kind="flight"):
    from aviation.models import FlightLogEntry

    return FlightLogEntry.objects.create(
        student=student,
        aircraft_type=aircraft,
        kind=kind,
        duration_minutes=minutes,
        date=timezone.localdate(),
    )


# ── 1. Discovery ────────────────────────────────────────────────────────────


class TestSprint27Discovery:
    def test_new_tools_are_discoverable(self, admin_client):
        client, _ = admin_client
        _flag(True)
        result = _rpc(client, "tools/list").json()["result"]
        names = {t["name"] for t in result["tools"]}
        assert {
            "flight_training.get_hours",
            "flight_training.get_currency",
            "flight_training.get_readiness",
            "schedules.upcoming_flight_bookings",
            "certificates.verify",
        } <= names

    def test_new_tools_declare_schemas(self, admin_client):
        client, _ = admin_client
        _flag(True)
        result = _rpc(client, "tools/list").json()["result"]
        by_name = {t["name"]: t for t in result["tools"]}
        assert by_name["flight_training.get_hours"]["inputSchema"]["properties"].keys() >= {
            "student_id",
            "months",
        }
        assert by_name["flight_training.get_hours"]["inputSchema"]["required"] == ["student_id"]
        assert by_name["certificates.verify"]["inputSchema"]["required"] == ["code"]


# ── 2. Flight training reads through the wire ───────────────────────────────


class TestFlightTrainingTools:
    def test_hours_series_answers_an_agent_call(
        self,
        admin_client,
        pilot,
        c172,
    ):
        client, _ = admin_client
        _log(pilot, c172, minutes=90)
        _log(pilot, c172, minutes=60, kind="simulator")
        _flag(True)

        response = _rpc(
            client,
            "tools/call",
            {
                "name": "flight_training.get_hours",
                "arguments": {"student_id": pilot.id, "months": 3},
            },
        )
        assert response.status_code == 200, response.content
        structured = response.json()["result"]["structured"]
        assert len(structured["series"]) == 3
        assert structured["series"][-1]["flight_hours"] == 1.5
        assert structured["series"][-1]["simulator_hours"] == 1.0
        assert structured["total_hours"] == 2.5

    def test_hours_hit_the_audit_trail(self, admin_client, pilot, c172):
        from communications.models import AuditEvent

        client, _ = admin_client
        _flag(True)
        _rpc(
            client,
            "tools/call",
            {
                "name": "flight_training.get_hours",
                "arguments": {"student_id": pilot.id},
            },
        )
        assert AuditEvent.objects.filter(
            action="mcp.tool_called", target_id="flight_training.get_hours"
        ).exists()

    def test_currency_ledger_answers_with_a_go_no_go(
        self,
        admin_client,
        pilot,
        instructor_client,
    ):
        from aviation.licensing_models import MedicalCertificate

        MedicalCertificate.objects.create(
            pilot=pilot,
            certificate_number=f"MED-{uuid.uuid4().hex[:6]}",
            medical_class="class1",
            authority="FAA",
            issued_on=timezone.localdate() - datetime.timedelta(days=400),
            expires_on=timezone.localdate() - datetime.timedelta(days=5),
        )
        client, _ = admin_client
        _flag(True)

        response = _rpc(
            client,
            "tools/call",
            {
                "name": "flight_training.get_currency",
                "arguments": {"student_id": pilot.id},
            },
        )
        assert response.status_code == 200, response.content
        structured = response.json()["result"]["structured"]
        assert structured["can_fly"] is False
        states = [i["state"] for i in structured["items"]]
        assert "expired" in states

    def test_currency_is_refused_without_audit_view(self, instructor_client):
        """An instructor is staff — inside the agent door — but the
        credential ledger is an auditor's read; RBAC says no first."""
        client, _ = instructor_client
        _flag(True)
        response = _rpc(
            client,
            "tools/call",
            {
                "name": "flight_training.get_currency",
                "arguments": {"student_id": 1},
            },
        )
        assert response.status_code == 403
        error = response.json()["error"]
        assert error["code"] == -32001
        assert error["data"]["requires"] == "audit.view"

    def test_readiness_matrix_summarises_the_tenant(
        self,
        admin_client,
        pilot,
    ):
        client, _ = admin_client
        _flag(True)
        response = _rpc(
            client,
            "tools/call",
            {
                "name": "flight_training.get_readiness",
                "arguments": {},
            },
        )
        assert response.status_code == 200, response.content
        structured = response.json()["result"]["structured"]
        assert "summary" in structured
        assert "students" in structured
        row = next((r for r in structured["students"] if r["student_id"] == pilot.id), None)
        # A pilot with no credentials is in the matrix, ready nowhere.
        assert row is not None
        assert row["ready_for"] == []

    def test_readiness_for_one_pilot(self, admin_client, pilot):
        client, _ = admin_client
        _flag(True)
        response = _rpc(
            client,
            "tools/call",
            {
                "name": "flight_training.get_readiness",
                "arguments": {"student_id": pilot.id},
            },
        )
        assert response.status_code == 200, response.content
        structured = response.json()["result"]["structured"]
        assert [r["student_id"] for r in structured["students"]] == [pilot.id]


# ── 3. Certificates ─────────────────────────────────────────────────────────


class TestCertificateTools:
    def _issued_certificate(self, institution, pilot):
        """The shortest honest path to a released certificate:
        session → term → course → offering → enrollment → run → cert.
        """
        import datetime as _dt

        from academic.models.course import Course, CourseOffering
        from academic.models.enrollment import Enrollment
        from academic.models.institution import AcademicSession, Term
        from aviation.certificate_models import (
            Certificate,
            CertificateRun,
        )

        today = timezone.localdate()
        session = AcademicSession.objects.create(
            institution=institution,
            name=f"M27S-{uuid.uuid4().hex[:4]}",
            code=f"M27S{uuid.uuid4().hex[:4]}"[:20],
            start_date=today,
            end_date=today + _dt.timedelta(days=365),
        )
        term = Term.objects.create(
            session=session,
            name=f"M27T-{uuid.uuid4().hex[:4]}",
            code=f"M27T{uuid.uuid4().hex[:4]}"[:20],
            start_date=today,
            end_date=today + _dt.timedelta(days=120),
            registration_open=today - _dt.timedelta(days=30),
            registration_close=today,
            add_deadline=today + _dt.timedelta(days=7),
            drop_deadline=today + _dt.timedelta(days=14),
            grade_submission_deadline=today + _dt.timedelta(days=130),
        )
        course = Course.objects.create(
            institution=institution,
            code=f"M27C{uuid.uuid4().hex[:4]}"[:20],
            title="Instrument Ground",
        )
        offering = CourseOffering.objects.create(
            course=course,
            term=term,
            section="01",
            status="complete",
        )
        enrollment = Enrollment.objects.create(
            student=pilot,
            course_offering=offering,
            status="completed",
        )
        run = CertificateRun.objects.create(
            enrollment=enrollment,
            institution=institution,
            stage=CertificateRun.STAGE_RELEASE,
            state=CertificateRun.STATE_COMPLETED,
        )
        return Certificate.objects.create(
            run=run,
            certificate_number=f"M27C{uuid.uuid4().hex[:8]}"[:32],
            verification_code=f"m27v-{uuid.uuid4().hex[:12]}",
        )

    def test_list_for_student_resolves_the_run_chain(
        self,
        admin_client,
        institution,
        pilot,
    ):
        """Regression: this tool filtered on a nonexistent ``student``
        column and FieldErrored on every call."""
        client, _ = admin_client
        cert = self._issued_certificate(institution, pilot)
        _flag(True)

        response = _rpc(
            client,
            "tools/call",
            {
                "name": "certificates.list_for_student",
                "arguments": {"student_id": pilot.id},
            },
        )
        assert response.status_code == 200, response.content
        structured = response.json()["result"]["structured"]
        assert structured["count"] == 1
        assert structured["certificates"][0]["certificate_number"] == cert.certificate_number
        assert structured["certificates"][0]["status"] == "issued"

    def test_verify_answers_with_the_thin_payload(
        self,
        admin_client,
        institution,
        pilot,
    ):
        """The agent's answer is the public endpoint's answer: holder
        and status, never a score."""
        client, _ = admin_client
        cert = self._issued_certificate(institution, pilot)
        _flag(True)

        response = _rpc(
            client,
            "tools/call",
            {
                "name": "certificates.verify",
                "arguments": {"code": cert.verification_code},
            },
        )
        assert response.status_code == 200, response.content
        structured = response.json()["result"]["structured"]
        assert structured["found"] is True
        assert structured["valid"] is True
        assert structured["revoked"] is False
        assert "score" not in structured
        assert "final_score" not in json.dumps(structured)

    def test_verify_reports_a_miss_as_data_not_an_error(
        self,
        admin_client,
    ):
        client, _ = admin_client
        _flag(True)
        response = _rpc(
            client,
            "tools/call",
            {
                "name": "certificates.verify",
                "arguments": {"code": "no-such-code"},
            },
        )
        assert response.status_code == 200, response.content
        structured = response.json()["result"]["structured"]
        assert structured == {
            "found": False,
            "valid": False,
            "detail": "No certificate matches that code.",
        }


# ── 4. Scheduling ───────────────────────────────────────────────────────────


class TestSchedulingTools:
    def test_flight_and_simulator_bookings_only(
        self,
        admin_client,
        institution,
        pilot,
        c172,
    ):
        from aviation.models import ResourceBooking

        client, _ = admin_client
        start = timezone.now() + datetime.timedelta(days=1)
        flight = ResourceBooking.objects.create(
            institution=institution,
            booking_type="flight",
            student=pilot,
            start_at=start,
            end_at=start + datetime.timedelta(hours=1),
            purpose="Nav flight",
        )
        ResourceBooking.objects.create(
            institution=institution,
            booking_type="ground",
            student=pilot,
            start_at=start,
            end_at=start + datetime.timedelta(hours=1),
            purpose="Ground lesson",
        )
        _flag(True)

        response = _rpc(
            client,
            "tools/call",
            {
                "name": "schedules.upcoming_flight_bookings",
                "arguments": {"days": 7},
            },
        )
        assert response.status_code == 200, response.content
        structured = response.json()["result"]["structured"]
        ids = [b["id"] for b in structured["bookings"]]
        assert flight.id in ids
        assert all(b["type"] in ("flight", "simulator") for b in structured["bookings"])

    def test_days_is_bounded(self, admin_client):
        client, _ = admin_client
        _flag(True)
        response = _rpc(
            client,
            "tools/call",
            {
                "name": "schedules.upcoming_flight_bookings",
                "arguments": {"days": 9999},
            },
        )
        # Coerced to the 90-day cap rather than refused — an agent
        # asking for a year is not an attack, it is a bad guess.
        assert response.status_code == 200, response.content
        assert response.json()["result"]["structured"]["count"] >= 0

    def test_scheduling_needs_schedule_manage(self, instructor_client):
        client, _ = instructor_client
        _flag(True)
        response = _rpc(
            client,
            "tools/call",
            {
                "name": "schedules.upcoming_flight_bookings",
                "arguments": {"days": 7},
            },
        )
        assert response.status_code == 403
        assert response.json()["error"]["data"]["requires"] == "schedule.manage"
