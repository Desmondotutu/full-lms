"""
Sprint 27 — the aggregate aviation reports the Blackboard mapping doc
files as *new* features (rows #27–33):

1. **Flight-hours progression** — a pilot charts their own hours by
   month (flight vs simulator vs cumulative); anyone charting *another*
   pilot's hours needs instructor/audit rights. Students hold
   ``enrollment.view`` (it is how they see their own enrolments), so a
   pure-student role is explicitly excluded from the cross-pilot read.
2. **Simulator usage** — the fleet aggregate sits behind
   schedule.manage / audit.export: a student asking how many hours the
   FNPT ran last month gets a 403.
3. **Regulatory compliance dashboard** — credential expiry buckets +
   per-authority readiness, behind audit rights, with loud 400s naming
   the known parameters (horizon_days, authority) instead of silently
   defaulting. Every tenant-wide read — JSON or CSV — writes an audit
   line; the export format must not be an audit blind spot.

Own-rows-only cleanup, like every other aviation suite: the shared
``test`` schema must not leak state between files.
"""

from __future__ import annotations

import datetime
import uuid

import pytest
from django.utils import timezone

from tests.aviation.test_training_programs import (
    API,
    _client,
    _user,
)

FLIGHT_HOURS = f"{API}/reports/flight-hours/"
SIM_USAGE = f"{API}/reports/simulator-usage/"
COMPLIANCE = f"{API}/reports/regulatory-compliance/"

pytestmark = pytest.mark.django_db


def _days(n: int) -> datetime.date:
    return timezone.localdate() + datetime.timedelta(days=n)


# ── Fixtures / helpers ──────────────────────────────────────────────────────


@pytest.fixture(autouse=True)
def _clean_own_rows(db):
    """Delete only the rows this file creates (scoped to our own
    institution / users / actions — the shared schema holds everyone
    else's rows too)."""
    yield
    from academic.models.institution import Institution
    from aviation.licensing_models import MedicalCertificate, PilotLicense
    from aviation.models import AircraftType, FlightLogEntry, ResourceBooking
    from aviation.simulator_models import Simulator, SimulatorSession
    from communications.models import AuditEvent

    ours = Institution.objects.filter(name__startswith="Report Academy")
    SimulatorSession.objects.filter(simulator__institution__in=ours).delete()
    FlightLogEntry.objects.filter(aircraft_type__institution__in=ours).delete()
    ResourceBooking.objects.filter(institution__in=ours).delete()
    Simulator.objects.filter(institution__in=ours).delete()
    AircraftType.objects.filter(institution__in=ours).delete()
    ours.delete()
    PilotLicense.objects.filter(pilot__email__startswith="rpt").delete()
    MedicalCertificate.objects.filter(pilot__email__startswith="rpt").delete()
    AuditEvent.objects.filter(
        action__in=[
            "aviation.simulator_usage_reported",
            "aviation.regulatory_compliance_reported",
        ]
    ).delete()


@pytest.fixture
def institution(db):
    from academic.models.institution import Institution

    return Institution.objects.create(
        name=f"Report Academy {uuid.uuid4().hex[:6]}",
        short_name=f"RPT{uuid.uuid4().hex[:4]}",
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
def fnpt(institution):
    from aviation.models import AircraftType

    return AircraftType.objects.create(
        institution=institution,
        code=f"FNPT-{uuid.uuid4().hex[:4]}",
        manufacturer="CAE",
        simulator_only=True,
    )


@pytest.fixture
def unit(institution, fnpt):
    from aviation.simulator_models import Simulator

    return Simulator.objects.create(
        institution=institution,
        code=f"RPT-{uuid.uuid4().hex[:4]}",
        name="Report bay",
        aircraft_type=fnpt,
        manufacturer="CAE",
        model="FNPT II",
        qualification_level="fnpt",
        location="Hall",
    )


@pytest.fixture
def student(db):
    return _user("rptstudent", "student")


@pytest.fixture
def other_student(db):
    return _user("rptother", "student")


@pytest.fixture
def instructor(db):
    return _user("rptinstr", "instructor")


@pytest.fixture
def coordinator(db):
    return _user("rptcoord", "training_coordinator", is_staff=True)


@pytest.fixture
def compliance_officer(db):
    return _user("rptcomp", "compliance_officer")


def _log(student, *, minutes=60, kind="flight", day_offset=0, aircraft=None):
    from aviation.models import FlightLogEntry

    return FlightLogEntry.objects.create(
        student=student,
        aircraft_type=aircraft,
        kind=kind,
        duration_minutes=minutes,
        date=timezone.localdate() + datetime.timedelta(days=day_offset),
    )


# ── 1. Flight-hours progression ─────────────────────────────────────────────


class TestFlightHoursReport:
    def test_a_pilot_charts_their_own_hours(self, student, c172):
        _log(student, minutes=90, kind="flight", aircraft=c172)
        _log(student, minutes=60, kind="simulator", aircraft=c172)

        r = _client(student).get(FLIGHT_HOURS)
        assert r.status_code == 200
        data = r.data
        assert data["student"]["id"] == student.pk
        assert len(data["series"]) == 12
        current = data["series"][-1]
        assert current["flight_hours"] == 1.5
        assert current["simulator_hours"] == 1.0
        assert current["total_hours"] == 2.5
        assert data["totals"]["flight"] == 1.5
        assert data["totals"]["simulator"] == 1.0
        assert data["totals"]["total"] == 2.5
        # Cumulative ends at the total — the progression line's endpoint.
        assert data["series"][-1]["cumulative_hours"] == data["totals"]["total"]

    def test_cumulative_line_runs_oldest_first(self, student, c172):
        _log(student, minutes=120, aircraft=c172)  # day 0 = current month

        series = _client(student).get(FLIGHT_HOURS).data["series"]
        labels = [row["month"] for row in series]
        assert labels == sorted(labels)
        assert series[-1]["cumulative_hours"] == 2.0
        assert all(row["cumulative_hours"] == 0.0 for row in series[:-1])

    def test_months_is_a_validated_parameter(self, student):
        for bad in ("0", "37", "abc", "-5"):
            r = _client(student).get(f"{FLIGHT_HOURS}?months={bad}")
            assert r.status_code == 400, bad
            assert "months" in r.data["detail"]

    def test_months_is_honoured(self, student):
        r = _client(student).get(f"{FLIGHT_HOURS}?months=3")
        assert r.status_code == 200
        assert len(r.data["series"]) == 3

    def test_a_student_cannot_chart_another_pilots_hours(
        self,
        student,
        other_student,
        c172,
    ):
        """Students hold enrollment.view for their own enrolments —
        that must not leak into reading someone else's flight log."""
        _log(other_student, minutes=60, aircraft=c172)

        r = _client(student).get(f"{FLIGHT_HOURS}?student_id={other_student.pk}")
        assert r.status_code == 403

    def test_an_instructor_can_chart_a_students_hours(
        self,
        instructor,
        student,
        c172,
    ):
        _log(student, minutes=60, aircraft=c172)

        r = _client(instructor).get(f"{FLIGHT_HOURS}?student_id={student.pk}")
        assert r.status_code == 200
        assert r.data["student"]["id"] == student.pk
        assert r.data["totals"]["flight"] == 1.0

    def test_charting_yourself_needs_no_special_rights(self, student):
        """student_id == your own id is the default read, not a
        cross-pilot one — a student passes."""
        r = _client(student).get(f"{FLIGHT_HOURS}?student_id={student.pk}")
        assert r.status_code == 200

    def test_unknown_student_is_404_not_500(self, instructor):
        r = _client(instructor).get(f"{FLIGHT_HOURS}?student_id=999999")
        assert r.status_code == 404

    def test_non_numeric_student_id_is_404_not_500(self, instructor):
        r = _client(instructor).get(f"{FLIGHT_HOURS}?student_id=abc")
        assert r.status_code == 404

    def test_csv_export_carries_the_series_and_a_total(
        self,
        student,
        c172,
    ):
        _log(student, minutes=90, aircraft=c172)

        r = _client(student).get(f"{FLIGHT_HOURS}?as=csv")
        assert r.status_code == 200
        assert r["Content-Type"].startswith("text/csv")
        body = r.content.decode()
        header, *lines = body.strip().splitlines()
        assert header.startswith("month,flight_hours")
        assert any(line.startswith("TOTAL,") for line in lines)
        total_row = next(line for line in lines if line.startswith("TOTAL,"))
        assert ",1.5," in total_row

    def test_anonymous_is_rejected(self):
        from rest_framework.test import APIClient

        c = APIClient(SERVER_NAME="test.localhost")
        assert c.get(FLIGHT_HOURS).status_code in (401, 403)


# ── 2. Simulator usage ──────────────────────────────────────────────────────


class TestSimulatorUsageReport:
    def _deliver(self, student, unit, *, minutes, day_offset=0):
        """A delivered simulator session: booking → log entry → session."""
        from aviation.models import ResourceBooking
        from aviation.simulator_models import SimulatorSession

        start = timezone.now() + datetime.timedelta(days=day_offset)
        booking = ResourceBooking.objects.create(
            institution=unit.institution,
            booking_type="simulator",
            student=student,
            start_at=start,
            end_at=start + datetime.timedelta(minutes=minutes),
            purpose="Sim session",
        )
        entry = _log(
            student,
            minutes=minutes,
            kind="simulator",
            day_offset=day_offset,
            aircraft=unit.aircraft_type,
        )
        return SimulatorSession.objects.create(
            booking=booking,
            simulator=unit,
            log_entry=entry,
        )

    def test_a_student_cannot_read_fleet_usage(self, student, unit):
        assert _client(student).get(SIM_USAGE).status_code == 403

    def test_an_instructor_cannot_read_fleet_usage(self, instructor, unit):
        """Fleet utilisation is a schedule/audit read, not a teaching
        one — instructor holds neither gate."""
        assert _client(instructor).get(SIM_USAGE).status_code == 403

    def test_a_coordinator_reads_sessions_and_hours(
        self,
        coordinator,
        student,
        unit,
    ):
        self._deliver(student, unit, minutes=60, day_offset=0)
        self._deliver(student, unit, minutes=90, day_offset=0)

        r = _client(coordinator).get(SIM_USAGE)
        assert r.status_code == 200
        rows = [row for row in r.data["series"] if row["simulator"] == unit.code]
        assert len(rows) == 1  # both sessions are in the same month
        assert rows[0]["sessions"] == 2
        assert rows[0]["hours"] == 2.5
        assert r.data["totals"]["sessions"] >= 2

    def test_months_is_validated(self, coordinator):
        r = _client(coordinator).get(f"{SIM_USAGE}?months=0")
        assert r.status_code == 400
        assert "months" in r.data["detail"]

    def test_csv_export(self, coordinator, student, unit):
        self._deliver(student, unit, minutes=60)

        r = _client(coordinator).get(f"{SIM_USAGE}?as=csv")
        assert r.status_code == 200
        assert r["Content-Type"].startswith("text/csv")
        assert 'filename="simulator-usage.csv"' in r["Content-Disposition"]
        assert unit.code in r.content.decode()

    def test_both_formats_write_the_audit_line(
        self,
        coordinator,
        student,
        unit,
    ):
        from communications.models import AuditEvent

        self._deliver(student, unit, minutes=60)
        action = "aviation.simulator_usage_reported"
        before = AuditEvent.objects.filter(action=action).count()

        assert _client(coordinator).get(SIM_USAGE).status_code == 200
        assert AuditEvent.objects.filter(action=action).count() == before + 1

        # The CSV export is the same tenant-wide read — it must not be
        # an audit blind spot just because the bytes leave as a file.
        assert _client(coordinator).get(f"{SIM_USAGE}?as=csv").status_code == 200
        assert AuditEvent.objects.filter(action=action).count() == before + 2


# ── 3. Regulatory compliance dashboard ──────────────────────────────────────


class TestRegulatoryComplianceDashboard:
    @pytest.fixture
    def pilot(self, db):
        return _user("rptpilot", "student")

    @pytest.fixture
    def expired_pilot(self, pilot, instructor):
        from aviation.licensing_models import MedicalCertificate

        MedicalCertificate.objects.create(
            pilot=pilot,
            certificate_number=f"MED-{uuid.uuid4().hex[:6]}",
            medical_class="class1",
            authority="FAA",
            issued_on=_days(-400),
            expires_on=_days(-5),
            recorded_by=instructor,
        )
        return pilot

    def test_a_student_cannot_read_the_dashboard(self, student):
        assert _client(student).get(COMPLIANCE).status_code == 403

    def test_a_coordinator_cannot_read_the_dashboard(self, coordinator):
        """schedule.manage schedules; it does not open the credential
        vault — audit.view / audit.export do."""
        assert _client(coordinator).get(COMPLIANCE).status_code == 403

    def test_a_compliance_officer_reads_the_dashboard(
        self,
        compliance_officer,
        expired_pilot,
    ):
        r = _client(compliance_officer).get(COMPLIANCE)
        assert r.status_code == 200
        data = r.data
        assert data["credentials"]["medical"]["expired"] >= 1
        blocked_ids = [row["id"] for row in data["pilots_with_expired_or_expiring"]]
        assert expired_pilot.pk in blocked_ids
        assert len(data["readiness"]) == 8  # all eight authorities
        codes = [row["code"] for row in data["readiness"]]
        assert "faa" in codes
        assert all(0.0 <= row["percent"] <= 100.0 for row in data["readiness"])

    def test_horizon_days_is_validated(self, compliance_officer):
        for bad in ("-1", "366", "soon"):
            r = _client(compliance_officer).get(f"{COMPLIANCE}?horizon_days={bad}")
            assert r.status_code == 400, bad
            assert "horizon_days" in r.data["detail"]

    def test_horizon_days_narrows_the_buckets(self, compliance_officer):
        from aviation.licensing_models import MedicalCertificate

        pilot = _user("rptsoon", "student")
        MedicalCertificate.objects.create(
            pilot=pilot,
            certificate_number=f"MED-{uuid.uuid4().hex[:6]}",
            medical_class="class1",
            authority="FAA",
            issued_on=_days(-300),
            expires_on=_days(45),
        )
        far = _client(compliance_officer).get(f"{COMPLIANCE}?horizon_days=60").data
        near = _client(compliance_officer).get(f"{COMPLIANCE}?horizon_days=7").data
        assert far["credentials"]["medical"]["expiring"] >= 1
        assert (
            near["credentials"]["medical"].get("expiring", 0)
            < far["credentials"]["medical"]["expiring"]
        )

    def test_unknown_authority_is_a_loud_400(self, compliance_officer):
        r = _client(compliance_officer).get(f"{COMPLIANCE}?authority=XYZ")
        assert r.status_code == 400
        assert "XYZ" in r.data["detail"]
        assert "faa" in r.data["known"]

    def test_authority_filter_narrows_readiness(self, compliance_officer):
        all_rows = _client(compliance_officer).get(COMPLIANCE).data
        # The uppercase spelling a regulator types is accepted too.
        one = _client(compliance_officer).get(f"{COMPLIANCE}?authority=FAA").data
        assert len(all_rows["readiness"]) == 8
        assert len(one["readiness"]) == 1
        assert one["readiness"][0]["code"] == "faa"

    def test_csv_export(self, compliance_officer, expired_pilot):
        r = _client(compliance_officer).get(f"{COMPLIANCE}?as=csv")
        assert r.status_code == 200
        assert r["Content-Type"].startswith("text/csv")
        body = r.content.decode()
        assert body.splitlines()[0].startswith("authority,name,ready")
        assert "Federal Aviation Administration" in body

    def test_both_formats_write_the_audit_line(self, compliance_officer):
        from communications.models import AuditEvent

        action = "aviation.regulatory_compliance_reported"
        before = AuditEvent.objects.filter(action=action).count()

        assert _client(compliance_officer).get(COMPLIANCE).status_code == 200
        assert AuditEvent.objects.filter(action=action).count() == before + 1

        assert _client(compliance_officer).get(f"{COMPLIANCE}?as=csv").status_code == 200
        assert AuditEvent.objects.filter(action=action).count() == before + 2

    def test_failed_validation_writes_no_audit_line(
        self,
        compliance_officer,
    ):
        from communications.models import AuditEvent

        action = "aviation.regulatory_compliance_reported"
        before = AuditEvent.objects.filter(action=action).count()
        assert _client(compliance_officer).get(f"{COMPLIANCE}?authority=XYZ").status_code == 400
        assert AuditEvent.objects.filter(action=action).count() == before
