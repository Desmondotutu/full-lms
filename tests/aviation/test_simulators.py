"""
Sprint 15 — simulator fleet management (Phase 3, Part III §3.7).

The sprint's acceptance criterion in one sentence: *a student books a
simulator, completes a session, and the hours appear in their training
record counted per the configured authority's rules.*

The tests below are arranged around the six plan tasks:

1. **Registry** — type, model, qualification level, location, status.
2. **Usage dashboard** — available / in use / maintenance / reserved /
   retired, derived rather than stored.
3. **Booking** — conflict detection delegated to Sprint 10, with the
   alternative this sprint adds: another unit of the same type, free now.
4. **Session logging** — hours, scenario, instructor and student written to
   the Phase 2 training record without anyone retyping them.
5. **Maintenance** — qualification checks, calibration, downtime.
6. **Compliance** — hours counted against the configured authority, reusing
   the Sprint 11 rule set rather than a second copy of it.

Like every suite in this directory, the file owns its rows: the shared
``test`` schema is seeded for browser work and the duty ledger is
tenant-wide, so a leftover unit would silently satisfy an assertion. The
deletes run *before* each test.
"""

import datetime
import uuid
from decimal import Decimal
from urllib.parse import quote

import pytest
from django.utils import timezone

from tests.aviation.test_training_programs import (
    API,
    _client,
    _user,
)

SIMULATORS = f"{API}/simulators/"
MAINTENANCE = f"{API}/simulator-maintenance/"
SESSIONS = f"{API}/simulator-sessions/"
COMPLIANCE = f"{API}/simulator-compliance/"

pytestmark = pytest.mark.django_db


# ---------------------------------------------------------------------------
# Fixtures / helpers
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def empty_fleet(db):
    """These tests own the fleet, the schedule and the training records."""
    from aviation.models import (
        AircraftTypeCertificate,
        FlightLogEntry,
        ResourceBooking,
    )
    from aviation.simulator_models import (
        Simulator,
        SimulatorMaintenance,
        SimulatorSession,
    )

    SimulatorSession.objects.all().delete()
    SimulatorMaintenance.objects.all().delete()
    ResourceBooking.objects.all().delete()
    Simulator.objects.all().delete()
    FlightLogEntry.objects.all().delete()
    AircraftTypeCertificate.objects.all().delete()


@pytest.fixture
def institution(db):
    from academic.models.institution import Institution

    return Institution.objects.create(
        name=f"Sim Academy {uuid.uuid4().hex[:6]}",
        short_name=f"SIM{uuid.uuid4().hex[:4]}",
    )


@pytest.fixture
def fnpt(institution):
    from aviation.models import AircraftType

    return AircraftType.objects.create(
        institution=institution, code="FNPT-II", manufacturer="CAE",
        simulator_only=True,
    )


@pytest.fixture
def atd(institution):
    from aviation.models import AircraftType

    return AircraftType.objects.create(
        institution=institution, code="ATD-300", manufacturer="Rediff",
        simulator_only=True,
    )


@pytest.fixture
def c172(institution):
    """A flyable type — for proving a simulator may not deliver one."""
    from aviation.models import AircraftType

    return AircraftType.objects.create(
        institution=institution, code="C172", manufacturer="Cessna",
    )


@pytest.fixture
def coordinator(db):
    return _user("simcoord", "training_coordinator", is_staff=True)


@pytest.fixture
def student(db):
    return _user("simstudent", "student")


@pytest.fixture
def instructor(db):
    return _user("siminstr", "instructor")


@pytest.fixture
def unit(fnpt, institution):
    return _simulator(institution, fnpt, code="FNPT-02")


@pytest.fixture
def twin(fnpt, institution):
    """A second unit of the same type — the alternative under test."""
    return _simulator(institution, fnpt, code="FNPT-03")


def _simulator(institution, aircraft_type, **overrides):
    from aviation.simulator_models import Simulator

    fields = {
        "institution": institution,
        "code": "FNPT-01",
        "name": "FNPT II bay 1",
        "aircraft_type": aircraft_type,
        "manufacturer": "CAE",
        "model": "FNPT II",
        "qualification_level": "fnpt",
        "location": "Simulator hall",
    }
    fields.update(overrides)
    return Simulator.objects.create(**fields)


def _dt(day_offset=1, hour=9, minute=0):
    day = timezone.localdate() + datetime.timedelta(days=day_offset)
    return timezone.make_aware(
        datetime.datetime.combine(day, datetime.time(hour, minute))
    )


def _past(day_offset=1, hour=9, minute=0):
    """A window that has already happened, so a session may be logged."""
    start = _dt(-day_offset, hour)
    return start, start + datetime.timedelta(hours=2)


def _certify(pilot, aircraft_type):
    from aviation.models import AircraftTypeCertificate

    AircraftTypeCertificate.objects.create(
        pilot=pilot, aircraft_type=aircraft_type,
        issued_on=timezone.localdate() - datetime.timedelta(days=365),
    )


def _maintenance(simulator, **overrides):
    from aviation.simulator_models import SimulatorMaintenance

    fields = {
        "simulator": simulator,
        "kind": "calibration",
        "status": "in_progress",
        "scheduled_for": _dt(0, 6),
    }
    fields.update(overrides)
    return SimulatorMaintenance.objects.create(**fields)


def _book(client, simulator_id, **overrides):
    payload = {
        "student": None,
        "instructor": None,
        "start_at": _dt(1, 9).isoformat(),
        "end_at": _dt(1, 11).isoformat(),
        "purpose": "PPL stage 3 — instrument scan",
    }
    payload.update(overrides)
    payload = {k: v for k, v in payload.items() if v is not None}
    return client.post(f"{SIMULATORS}{simulator_id}/book/", payload, format="json")


# ---------------------------------------------------------------------------
# 1. The registry
# ---------------------------------------------------------------------------


class TestRegistry:
    def test_a_coordinator_registers_a_unit(self, coordinator, fnpt):
        response = _client(coordinator).post(
            SIMULATORS,
            {
                "code": "ATD-07",
                "name": "ATD bay 2",
                "aircraft_type": fnpt.pk,
                "manufacturer": "Rediff",
                "model": "ATD 300",
                "qualification_level": "atd",
                "location": "Simulator hall",
            },
            format="json",
        )
        assert response.status_code == 201, response.data
        assert response.data["code"] == "ATD-07"
        assert response.data["aircraft_type_code"] == "FNPT-II"

    def test_a_student_reads_the_registry_but_cannot_write(self, student, fnpt):
        client = _client(student)
        assert client.get(SIMULATORS).status_code == 200
        response = client.post(
            SIMULATORS,
            {"code": "ATD-08", "name": "Nope", "aircraft_type": fnpt.pk},
            format="json",
        )
        assert response.status_code == 403

    def test_a_simulator_may_not_deliver_a_flyable_type(self, coordinator, c172):
        response = _client(coordinator).post(
            SIMULATORS,
            {"code": "C172-SIM", "name": "Fake", "aircraft_type": c172.pk},
            format="json",
        )
        assert response.status_code == 400
        assert "simulator-only" in str(response.data).lower()

    def test_a_retired_unit_cannot_also_be_active(self, coordinator, unit):
        response = _client(coordinator).patch(
            f"{SIMULATORS}{unit.pk}/", {"status": "retired"}, format="json",
        )
        assert response.status_code == 400
        assert "is_active" in response.data

    def test_a_code_is_unique_within_the_institution(self, coordinator, unit):
        response = _client(coordinator).post(
            SIMULATORS,
            {
                "code": unit.code, "name": "Clone",
                "aircraft_type": unit.aircraft_type_id,
            },
            format="json",
        )
        assert response.status_code == 400
        assert "code" in response.data

    def test_the_qualification_level_is_a_regulatory_class(self, coordinator, fnpt):
        response = _client(coordinator).post(
            SIMULATORS,
            {
                "code": "BAD-1", "name": "Bad",
                "aircraft_type": fnpt.pk, "qualification_level": "platinum",
            },
            format="json",
        )
        assert response.status_code == 400
        assert "qualification_level" in response.data


# ---------------------------------------------------------------------------
# 2. The usage dashboard
# ---------------------------------------------------------------------------


def _board(client, at=None):
    url = f"{SIMULATORS}board/"
    if at is not None:
        # Percent-encode: a raw `+` in a query string is a space, which
        # would quietly turn the offset into `10:00:00 00:00`.
        url += f"?at={quote(at.isoformat(), safe='')}"
    response = client.get(url)
    assert response.status_code == 200, response.content
    return response.data


def _mid_morning(day_offset=0):
    """A moment inside opening hours on a chosen day.

    The board is a *teaching-day* surface: `unit_state` looks ahead to
    `CLOSING_HOUR` (20:00) and, once the day is over, rolls into the next
    one. Anything asking the board what it sees must therefore say **when**
    it is looking, or the answer depends on what time the suite happens to
    run. Pinning the hour is the difference between a test that states a
    rule and one that states the clock.
    """
    day = timezone.localdate() + datetime.timedelta(days=day_offset)
    return timezone.make_aware(
        datetime.datetime.combine(day, datetime.time(10, 0))
    )


class TestBoard:
    def test_a_free_unit_reads_available(self, coordinator, unit):
        row = _board(_client(coordinator))["rows"][0]
        assert row["status"] == "available"
        assert row["location"] == "Simulator hall"
        # The board card already prints the qualification level and the
        # location, so the detail line must not restate either of them.
        assert "Flight Navigation Procedural Trainer" not in row["detail"]
        assert row["location"] not in row["detail"]
        # What it does say is the hardware, which the card does not carry.
        assert "CAE" in row["detail"]
        assert "FNPT II" in row["detail"]

    def test_a_unit_in_a_session_reads_in_use(self, coordinator, unit, student,
                                              instructor):
        _certify(student, unit.aircraft_type)
        now = timezone.now()
        _book(_client(coordinator), unit.pk, student=student.pk,
              instructor=instructor.pk,
              start_at=(now - datetime.timedelta(minutes=30)).isoformat(),
              end_at=(now + datetime.timedelta(minutes=30)).isoformat())
        row = _board(_client(coordinator))["rows"][0]
        assert row["status"] == "in_use"
        assert row["until"]

    def test_a_unit_booked_later_today_reads_reserved(self, coordinator, unit,
                                                       student):
        """Same clock trap as the test below, caught later in the suite.

        "Later today" only exists inside the teaching day: booked two wall
        hours from now, the booking lands past ``CLOSING_HOUR`` on any run
        after 18:00 and the board — which looks no further than closing
        time — correctly reports the unit available. The moment is pinned
        and the booking is anchored to it, so the rule under test is
        "a booking later the same day reads reserved", not the clock.
        """
        _certify(student, unit.aircraft_type)
        morning = _mid_morning()
        later = morning + datetime.timedelta(hours=2)
        _book(_client(coordinator), unit.pk, student=student.pk,
              start_at=later.isoformat(),
              end_at=(later + datetime.timedelta(hours=2)).isoformat())
        row = _board(_client(coordinator), at=morning)["rows"][0]
        assert row["status"] == "reserved"
        assert row["until"]

    def test_a_free_unit_still_shows_its_next_booking(self, coordinator, unit,
                                                      student):
        """"Available" means free *now*; tomorrow's session is still news.

        Asked at 10:00, with the booking tomorrow at 09:00. The moment is
        explicit because this used to read the wall clock, and it only held
        between 06:00 and 20:00 local: after closing time the board rolls
        into the next teaching day on purpose, which makes tomorrow's 09:00
        a `reserved` unit — correct behaviour, wrong test, and a failure
        that only reproduced on night runs.
        """
        _certify(student, unit.aircraft_type)
        _book(_client(coordinator), unit.pk, student=student.pk)
        row = _board(_client(coordinator), at=_mid_morning())["rows"][0]
        assert row["status"] == "available"
        assert row["next_booking"]["booking"]
        assert row["next_booking"]["student"]

    def test_a_long_session_is_still_in_use_two_hours_in(self, coordinator, unit,
                                                         student):
        """
        The overlap question, asked properly.

        A window scan from "now" for an hour would report this unit free
        while a three-hour session that started at 09:00 is still running at
        11:30 — the kind of bug a dashboard shows for exactly one hour a day.
        """
        _certify(student, unit.aircraft_type)
        start = timezone.now() - datetime.timedelta(hours=2)
        _book(_client(coordinator), unit.pk, student=student.pk,
              start_at=start.isoformat(),
              end_at=(start + datetime.timedelta(hours=3)).isoformat())
        row = _board(_client(coordinator))["rows"][0]
        assert row["status"] == "in_use"

    def test_an_open_maintenance_record_takes_the_unit_out_of_service(
        self, coordinator, unit,
    ):
        _maintenance(unit, kind="qualification_check", reference="QSC-014")
        # Asked at 10:00: the record is booked for 06:00 today, and the
        # board only takes a unit out of service from `scheduled_for` on.
        # Read off the wall clock this failed between midnight and 06:00 —
        # same clock dependency as the "free unit" test above.
        row = _board(_client(coordinator), at=_mid_morning())["rows"][0]
        assert row["status"] == "maintenance"
        assert "QSC-014" in row["detail"]
        assert row["open_maintenance"] == 1

    def test_a_future_check_does_not_take_the_unit_now(self, coordinator, unit):
        record = _maintenance(
            unit, status="scheduled",
            scheduled_for=_dt(5, 6), next_due=_dt(5, 6),
        )
        row = _board(_client(coordinator))["rows"][0]
        assert row["status"] == "available", "a check next week is not an outage"
        assert row["next_due"].startswith(
            record.next_due.date().isoformat()
        )

    def test_a_retired_unit_leaves_the_available_pool(self, coordinator, unit):
        unit.status = "retired"
        unit.is_active = False
        unit.save()
        row = _board(_client(coordinator))["rows"][0]
        assert row["status"] == "retired"

    def test_the_board_counts_and_sorts_exceptions_first(self, coordinator, unit,
                                                         twin, student):
        _certify(student, unit.aircraft_type)
        now = timezone.now()
        _book(_client(coordinator), unit.pk, student=student.pk,
              start_at=(now - datetime.timedelta(minutes=30)).isoformat(),
              end_at=(now + datetime.timedelta(minutes=30)).isoformat())
        payload = _board(_client(coordinator))
        assert payload["counts"]["in_use"] == 1
        assert payload["total"] == 2
        assert payload["rows"][0]["status"] == "in_use"

    def test_the_board_is_open_to_a_student(self, student, unit):
        """Story S8: see availability before asking for a session."""
        assert _board(_client(student))["total"] == 1


# ---------------------------------------------------------------------------
# 3. Booking
# ---------------------------------------------------------------------------


class TestBooking:
    def test_booking_creates_a_simulator_booking_on_that_unit(self, coordinator,
                                                              unit, student,
                                                              instructor):
        _certify(student, unit.aircraft_type)
        response = _book(_client(coordinator), unit.pk, student=student.pk,
                         instructor=instructor.pk)
        assert response.status_code == 201, response.data
        assert response.data["booking_type"] == "simulator"
        assert response.data["tail_number"] == unit.code
        assert response.data["simulator"] == unit.code
        assert response.data["duty_warnings"] == []

    def test_a_busy_unit_is_refused_with_the_free_units_named(self, coordinator,
                                                              unit, twin, student,
                                                              instructor):
        """
        The alternative this sprint adds: another *machine*, not an hour.

        A second student is used deliberately — booking with the same people
        would clash on the student, and the refusal would rightly be about
        them rather than about the unit.
        """
        _certify(student, unit.aircraft_type)
        other_student = _user("simstudent2", "student")
        _certify(other_student, unit.aircraft_type)
        client = _client(coordinator)
        assert _book(client, unit.pk, student=student.pk,
                     instructor=instructor.pk).status_code == 201

        response = _book(client, unit.pk, student=other_student.pk)
        assert response.status_code == 409, response.data
        codes = {a["code"] for a in response.data["alternatives"]}
        assert codes == {twin.code}, "name the free unit of the same type"
        assert twin.code in response.data["detail"]

    def test_two_units_of_the_same_type_run_at_once(self, coordinator, unit,
                                                    twin, student, instructor):
        """
        Different bays, same session, no conflict — and no surprise.

        The tail-number rule from Sprint 10 gives this for free: a booking
        holding FNPT-02 does not hold FNPT-03. Two bays open for the same
        syllabus stage is the normal case, not an edge case. (Two *students*,
        though: the same person cannot be in two simulators at once.)
        """
        _certify(student, unit.aircraft_type)
        second_student = _user("simstudent2", "student")
        _certify(second_student, unit.aircraft_type)
        client = _client(coordinator)
        assert _book(client, unit.pk, student=student.pk,
                     instructor=instructor.pk).status_code == 201
        assert _book(client, twin.pk, student=second_student.pk).status_code == 201

    def test_a_refusal_with_no_free_peer_still_offers_another_hour(self, coordinator,
                                                                unit, student):
        """No peer unit free ⇒ the Sprint 10 time alternatives carry the day."""
        _certify(student, unit.aircraft_type)
        client = _client(coordinator)
        _book(client, unit.pk, student=student.pk)
        response = _book(client, unit.pk, student=student.pk)
        assert response.status_code == 409
        assert response.data["detail"]
        alternatives = response.data["alternatives"]
        assert alternatives, "a refusal must always carry a way forward"
        assert all("start_at" in alt for alt in alternatives)
        assert all("code" not in alt for alt in alternatives), (
            "no unit is being offered, only times"
        )

    def test_a_retired_unit_cannot_be_booked(self, coordinator, unit, student):
        unit.status = "retired"
        unit.is_active = False
        unit.save()
        _certify(student, unit.aircraft_type)
        response = _book(_client(coordinator), unit.pk, student=student.pk)
        assert response.status_code == 409
        assert response.data["code"] == "simulator_retired"

    def test_a_unit_under_maintenance_cannot_be_booked(self, coordinator, unit,
                                                       student):
        _maintenance(unit)
        _certify(student, unit.aircraft_type)
        response = _book(_client(coordinator), unit.pk, student=student.pk)
        assert response.status_code == 409
        assert response.data["code"] == "simulator_maintenance"

    def test_the_sprint_10_type_certificate_gate_still_applies(self, coordinator,
                                                                unit, student):
        """No certificate on the simulator type means no session."""
        response = _book(_client(coordinator), unit.pk, student=student.pk)
        assert response.status_code == 409
        assert "certificate" in response.data["detail"].lower()

    def test_back_to_back_sessions_are_not_a_clash(self, coordinator, unit,
                                                   student, instructor):
        _certify(student, unit.aircraft_type)
        client = _client(coordinator)
        assert _book(client, unit.pk, student=student.pk,
                     instructor=instructor.pk).status_code == 201
        second = client.post(
            f"{SIMULATORS}{unit.pk}/book/",
            {
                "instructor": instructor.pk,
                "start_at": _dt(1, 11).isoformat(),
                "end_at": _dt(1, 13).isoformat(),
            },
            format="json",
        )
        assert second.status_code == 201, second.data

    def test_a_session_needs_somebody_to_teach_it(self, coordinator, unit):
        response = _book(_client(coordinator), unit.pk)
        assert response.status_code == 400


# ---------------------------------------------------------------------------
# 4. Session logging → the training record
# ---------------------------------------------------------------------------


class TestSessionLogging:
    def _booked(self, coordinator, unit, student, instructor, **overrides):
        _certify(student, unit.aircraft_type)
        start, end = _past()
        response = _book(_client(coordinator), unit.pk, student=student.pk,
                         instructor=instructor.pk,
                         start_at=start.isoformat(),
                         end_at=end.isoformat(), **overrides)
        assert response.status_code == 201, response.data
        return response.data["id"]

    def test_logging_writes_the_training_record(self, coordinator, unit, student,
                                                instructor):
        from aviation.models import FlightLogEntry

        booking_id = self._booked(coordinator, unit, student, instructor)
        response = _client(coordinator).post(
            f"{SESSIONS}{booking_id}/log/",
            {"scenario": "IFR approach in cloud", "duration_minutes": 100},
            format="json",
        )
        assert response.status_code == 201, response.data
        assert response.data["duration_minutes"] == 100
        assert response.data["scenario"] == "IFR approach in cloud"

        entry = FlightLogEntry.objects.get(pk=response.data["log_entry"])
        assert entry.kind == "simulator"
        assert entry.source == "simulator_session"
        assert entry.student_id == student.pk
        assert entry.instructor_id == instructor.pk
        assert entry.aircraft_type_id == unit.aircraft_type_id
        assert entry.created_by_id == coordinator.pk

    def test_logging_completes_the_booking(self, coordinator, unit, student,
                                           instructor):
        from aviation.models import ResourceBooking

        booking_id = self._booked(coordinator, unit, student, instructor)
        _client(coordinator).post(f"{SESSIONS}{booking_id}/log/", {},
                                  format="json")
        assert ResourceBooking.objects.get(pk=booking_id).status == "completed"

    def test_the_hours_appear_in_the_training_record(self, coordinator, unit,
                                                     student, instructor):
        from aviation.services.training_record import hours_summary

        booking_id = self._booked(coordinator, unit, student, instructor)
        _client(coordinator).post(
            f"{SESSIONS}{booking_id}/log/", {"duration_minutes": 90},
            format="json",
        )
        summary = hours_summary(student)
        assert summary["by_kind"]["simulator"]["hours"] == 1.5
        assert summary["by_kind"]["simulator"]["count"] == 1

    def test_the_default_duration_is_the_booked_slot(self, coordinator, unit,
                                                     student, instructor):
        booking_id = self._booked(coordinator, unit, student, instructor)
        response = _client(coordinator).post(f"{SESSIONS}{booking_id}/log/", {},
                                             format="json")
        assert response.data["duration_minutes"] == 120

    def test_a_session_cannot_be_logged_twice(self, coordinator, unit, student,
                                              instructor):
        booking_id = self._booked(coordinator, unit, student, instructor)
        client = _client(coordinator)
        assert client.post(f"{SESSIONS}{booking_id}/log/", {},
                           format="json").status_code == 201
        second = client.post(f"{SESSIONS}{booking_id}/log/", {}, format="json")
        assert second.status_code == 409
        assert second.data["code"] == "already_logged"

    def test_hours_cannot_be_logged_before_the_session_starts(self, coordinator,
                                                               unit, student,
                                                               instructor):
        _certify(student, unit.aircraft_type)
        response = _book(_client(coordinator), unit.pk, student=student.pk,
                         instructor=instructor.pk)
        booking_id = response.data["id"]
        refused = _client(coordinator).post(
            f"{SESSIONS}{booking_id}/log/", {}, format="json",
        )
        assert refused.status_code == 409
        assert refused.data["code"] == "not_started"

    def test_a_cancelled_session_cannot_be_logged(self, coordinator, unit,
                                                  student, instructor):
        booking_id = self._booked(coordinator, unit, student, instructor)
        client = _client(coordinator)
        assert client.post(f"{SESSIONS}{booking_id}/cancel/",
                           {"reason": "Simulator unserviceable"},
                           format="json").status_code == 200
        refused = client.post(f"{SESSIONS}{booking_id}/log/", {}, format="json")
        assert refused.status_code == 409
        assert refused.data["code"] == "booking_cancelled"

    def test_cancelling_frees_the_unit_again(self, coordinator, unit, student):
        _certify(student, unit.aircraft_type)
        response = _book(_client(coordinator), unit.pk, student=student.pk)
        booking_id = response.data["id"]
        _client(coordinator).post(f"{SESSIONS}{booking_id}/cancel/",
                                  {"reason": "Instructor unwell"},
                                  format="json")
        row = _board(_client(coordinator))["rows"][0]
        assert row["status"] == "available"

    def test_a_session_longer_than_its_slot_is_refused(self, coordinator, unit,
                                                        student, instructor):
        booking_id = self._booked(coordinator, unit, student, instructor)
        refused = _client(coordinator).post(
            f"{SESSIONS}{booking_id}/log/", {"duration_minutes": 300},
            format="json",
        )
        assert refused.status_code == 409
        assert refused.data["code"] == "duration_overrun"

    def test_a_normal_overrun_is_accepted(self, coordinator, unit, student,
                                          instructor):
        booking_id = self._booked(coordinator, unit, student, instructor)
        response = _client(coordinator).post(
            f"{SESSIONS}{booking_id}/log/", {"duration_minutes": 140},
            format="json",
        )
        assert response.status_code == 201, response.data

    def test_an_unregistered_unit_code_is_refused(self, coordinator, unit,
                                                  student, instructor):
        from aviation.models import ResourceBooking

        booking_id = self._booked(coordinator, unit, student, instructor)
        booking = ResourceBooking.objects.get(pk=booking_id)
        booking.tail_number = "GHOST-99"
        booking.save(update_fields=["tail_number"])
        response = _client(coordinator).post(f"{SESSIONS}{booking_id}/log/", {},
                                             format="json")
        assert response.status_code == 409
        assert response.data["code"] == "unknown_simulator"

    def test_a_flight_booking_is_not_a_simulator_session(self, coordinator,
                                                         unit, student):
        from aviation.models import ResourceBooking

        booking = ResourceBooking.objects.create(
            institution=unit.institution, booking_type="ground",
            student=student, start_at=_dt(-1, 9),
            end_at=_dt(-1, 11), purpose="Briefing",
        )
        response = _client(coordinator).post(
            f"{SESSIONS}{booking.pk}/log/", {}, format="json",
        )
        assert response.status_code == 409
        assert response.data["code"] == "not_a_simulator_session"

    def test_a_student_cannot_log_someone_elses_hours(self, coordinator, unit,
                                                       student, instructor):
        booking_id = self._booked(coordinator, unit, student, instructor)
        response = _client(student).post(f"{SESSIONS}{booking_id}/log/", {},
                                         format="json")
        assert response.status_code == 403

    def test_the_session_keeps_the_provenance_of_its_hours(self, coordinator,
                                                           unit, student,
                                                           instructor):
        from aviation.simulator_models import SimulatorSession

        booking_id = self._booked(coordinator, unit, student, instructor)
        logged = _client(coordinator).post(f"{SESSIONS}{booking_id}/log/", {},
                                           format="json").data
        session = SimulatorSession.objects.get(booking_id=booking_id)
        assert session.log_entry_id == logged["log_entry"]
        assert session.simulator_id == unit.pk
        assert session.logged_by_id == coordinator.pk


# ---------------------------------------------------------------------------
# 5. Maintenance
# ---------------------------------------------------------------------------


class TestMaintenance:
    def test_a_coordinator_schedules_a_calibration(self, coordinator, unit):
        response = _client(coordinator).post(
            MAINTENANCE,
            {
                "simulator": unit.pk, "kind": "calibration",
                "scheduled_for": _dt(3, 8).isoformat(),
                "reference": "CAL-2026-07", "duration_minutes": 240,
            },
            format="json",
        )
        assert response.status_code == 201, response.data
        assert response.data["simulator_code"] == unit.code
        assert response.data["is_open"] is True, "open work, not yet an outage"
        assert response.data["is_out_of_service"] is False

    def test_completing_re_arms_the_next_check(self, coordinator, unit):
        client = _client(coordinator)
        record = _maintenance(unit, scheduled_for=_dt(0, 6))
        response = client.post(
            f"{MAINTENANCE}{record.pk}/complete/",
            {"next_due": _dt(90, 8).isoformat(), "reference": "CAL-2026-07"},
            format="json",
        )
        assert response.status_code == 200, response.data
        assert response.data["status"] == "completed"
        assert response.data["completed_at"]
        assert response.data["next_due"].startswith(
            (timezone.localdate() + datetime.timedelta(days=90)).isoformat()
        )
        assert response.data["is_open"] is False
        # ... and the unit is back in the pool.
        assert _board(client)["rows"][0]["status"] == "available"

    def test_completing_twice_is_a_conflict(self, coordinator, unit):
        record = _maintenance(unit, status="completed",
                              completed_at=_dt(0, 7))
        response = _client(coordinator).post(
            f"{MAINTENANCE}{record.pk}/complete/", {}, format="json",
        )
        assert response.status_code == 409

    def test_a_completed_record_needs_a_completion_time(self, coordinator, unit):
        response = _client(coordinator).post(
            MAINTENANCE,
            {
                "simulator": unit.pk, "status": "completed",
                "scheduled_for": _dt(3, 8).isoformat(),
            },
            format="json",
        )
        assert response.status_code == 400
        assert "completed_at" in response.data

    def test_the_next_check_cannot_precede_this_one(self, coordinator, unit):
        response = _client(coordinator).post(
            MAINTENANCE,
            {
                "simulator": unit.pk, "scheduled_for": _dt(30, 8).isoformat(),
                "next_due": _dt(3, 8).isoformat(),
            },
            format="json",
        )
        assert response.status_code == 400
        assert "next_due" in response.data

    def test_a_student_reads_maintenance_but_cannot_write(self, student, unit):
        _maintenance(unit)
        client = _client(student)
        assert client.get(MAINTENANCE).status_code == 200
        response = client.post(
            MAINTENANCE,
            {"simulator": unit.pk, "scheduled_for": _dt(3, 8).isoformat()},
            format="json",
        )
        assert response.status_code == 403


# ---------------------------------------------------------------------------
# 6. Utilisation and regulatory hours
# ---------------------------------------------------------------------------


class TestUtilisation:
    def test_utilisation_is_booked_against_the_open_day(self, coordinator, unit,
                                                       student):
        _certify(student, unit.aircraft_type)
        day = timezone.localdate() + datetime.timedelta(days=1)
        start = timezone.make_aware(datetime.datetime.combine(day,
                                                              datetime.time(9)))
        _book(_client(coordinator), unit.pk, student=student.pk,
              start_at=start.isoformat(),
              end_at=(start + datetime.timedelta(hours=3)).isoformat())
        response = _client(coordinator).get(
            f"{SIMULATORS}utilisation/?date={day.isoformat()}"
        )
        assert response.status_code == 200, response.content
        payload = response.data
        assert payload["booked_hours"] == 3.0
        assert payload["open_hours"] == 14.0
        assert 20.0 < payload["utilisation_percent"] < 25.0


class TestCompliance:
    def _with_hours(self, coordinator, unit, student, instructor, minutes=180):
        _certify(student, unit.aircraft_type)
        start = timezone.now() - datetime.timedelta(days=3)
        response = _book(_client(coordinator), unit.pk, student=student.pk,
                         instructor=instructor.pk,
                         start_at=start.isoformat(),
                         end_at=(start + datetime.timedelta(hours=3)).isoformat())
        _client(coordinator).post(
            f"{SESSIONS}{response.data['id']}/log/",
            {"duration_minutes": minutes, "scenario": "Engine failure"},
            format="json",
        )

    def test_the_hours_are_counted_against_the_authority(self, coordinator, unit,
                                                         student, instructor):
        self._with_hours(coordinator, unit, student, instructor)
        response = _client(coordinator).get(
            f"{COMPLIANCE}?user={student.pk}&authority=easa"
        )
        assert response.status_code == 200, response.content
        payload = response.data
        assert payload["simulator_hours"] == 3.0
        assert payload["by_type"][0]["code"] == unit.aircraft_type.code
        assert payload["authority"] == "easa"
        assert len(payload["session_log"]) == 1
        assert payload["session_log"][0]["scenario"] == "Engine failure"
        assert payload["session_log"][0]["simulator"] == unit.code

    def test_the_authority_rule_carries_the_simulator_hours(self, coordinator,
                                                            unit, student,
                                                            instructor):
        self._with_hours(coordinator, unit, student, instructor)
        payload = _client(coordinator).get(
            f"{COMPLIANCE}?user={student.pk}"
        ).data
        rules = payload["authority_hours"]
        assert rules, "the authority's hour rule must report simulator hours"
        assert rules[0]["simulator_hours"] == 3.0

    def test_a_student_reads_their_own_hours(self, student):
        response = _client(student).get(COMPLIANCE)
        assert response.status_code == 200
        assert response.data["user_id"] == student.pk

    def test_reading_another_students_hours_needs_schedule_manage(self, student,
                                                                  coordinator):
        response = _client(student).get(f"{COMPLIANCE}?user={coordinator.pk}")
        assert response.status_code == 403

    def test_an_unknown_authority_is_a_400(self, student):
        response = _client(student).get(f"{COMPLIANCE}?authority=pirate")
        assert response.status_code == 400
        assert "easa" in response.data["authorities"]