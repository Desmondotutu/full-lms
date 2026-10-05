"""
Sprint 8 (Part III §3.2) — flight & simulator training records.

Covers the blueprint's acceptance criteria:

1. A complete student flight history — hours, checks, endorsements,
   signatures — is retrievable as a single traceable record
   (``GET /training-records/{id}/``), and *only* by the student or
   training staff.
2. E-signatures (Sprint 8 task 3): signer identity, timestamp and
   tamper-evidence. A signature verifies against the stored record; editing
   a signed fact must fail, not silently invalidate history.
3. Offline capture sync is idempotent on ``client_uuid`` — a retried sync
   never duplicates a flight.

Every denial is asserted in both directions where it matters (staff can, a
student cannot) so a test does not pass merely because the endpoint is
broken.
"""
import datetime
import uuid

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "AviationTest123!"

API = "/api/aviation"


def _today():
    """
    Today on the *application's* clock (campus time, ``settings.TIME_ZONE``).

    Not ``datetime.date.today()``: that reads the operating system's zone. A
    laptop east of campus is already on tomorrow between local midnight and
    the campus midnight, and every "performed today" entry then arrives
    future-dated and is refused — a test that passes at 09:00 and fails at
    23:00 depending on who runs it and where.
    """
    return timezone.localdate()


def _user(prefix, role, **extra):
    return CustomUser.objects.create_user(
        email=f"{prefix}_{uuid.uuid4().hex[:8]}@aviatolms.com",
        password=TEST_PASSWORD,
        first_name=extra.pop("first_name", prefix.title()),
        last_name=extra.pop("last_name", "Tester"),
        role=role,
        is_active=True,
        **extra,
    )


def _client(user):
    c = APIClient(SERVER_NAME=TEST_DOMAIN)
    c.force_authenticate(user)
    return c


@pytest.fixture
def institution(db):
    from academic.models.institution import Institution

    return Institution.objects.create(
        name=f"Flight Record Academy {uuid.uuid4().hex[:6]}",
        short_name=f"FRA{uuid.uuid4().hex[:4]}",
    )


@pytest.fixture
def student(db):
    return _user("frstudent", "student")


@pytest.fixture
def other_student(db):
    return _user("frother", "student")


@pytest.fixture
def instructor(db):
    return _user("frinstr", "instructor")


@pytest.fixture
def coordinator(db):
    return _user("frcoord", "training_coordinator", is_staff=True)


@pytest.fixture
def c172(db, institution):
    from aviation.models import AircraftType

    return AircraftType.objects.create(
        institution=institution, code="C172", manufacturer="Cessna",
    )


@pytest.fixture
def sim_only(db, institution):
    from aviation.models import AircraftType

    return AircraftType.objects.create(
        institution=institution, code="FNPT2", simulator_only=True,
    )


def _log_payload(student, aircraft_type, instructor=None, **overrides):
    payload = {
        "student": student.id,
        "aircraft_type": aircraft_type.id,
        "kind": "flight",
        "date": _today().isoformat(),
        "duration_minutes": 75,
        "role": "dual",
        "time_of_day": "day",
        "conditions": "vfr",
        "scenario": "Pattern work",
    }
    if instructor is not None:
        payload["instructor"] = instructor.id
    payload.update(overrides)
    return payload


def _create_log(client, **payload):
    return client.post(f"{API}/flight-logs/", payload, format="json")


# ---------------------------------------------------------------------------
# Flight & simulator log entries
# ---------------------------------------------------------------------------


class TestFlightLog:
    def test_student_logs_own_entry(self, student, c172):
        r = _create_log(_client(student), **_log_payload(student, c172))
        assert r.status_code == 201, r.content
        # Forced ownership: a student's POST is their own log row, whatever
        # the body claims.
        assert r.data["student"] == student.id
        assert r.data["hours"] == 1.25

    def test_student_cannot_log_for_someone_else(self, student, other_student, c172):
        r = _create_log(
            _client(student), **_log_payload(other_student, c172)
        )
        assert r.status_code == 201, r.content
        assert r.data["student"] == student.id  # coerced back to self

    def test_staff_logs_for_a_student(self, coordinator, student, c172):
        r = _create_log(
            _client(coordinator), **_log_payload(student, c172)
        )
        assert r.status_code == 201, r.content
        assert r.data["student"] == student.id

    def test_flight_on_simulator_only_type_rejected(self, student, sim_only):
        r = _create_log(
            _client(student), **_log_payload(student, sim_only)
        )
        assert r.status_code == 400
        assert "simulator-only" in str(r.content)

    def test_simulator_session_on_sim_only_type_allowed(self, student, sim_only):
        r = _create_log(
            _client(student), **_log_payload(student, sim_only, kind="simulator")
        )
        assert r.status_code == 201, r.content

    def test_future_date_rejected(self, student, c172):
        future = (_today() + datetime.timedelta(days=3)).isoformat()
        r = _create_log(
            _client(student), **_log_payload(student, c172, date=future)
        )
        assert r.status_code == 400

    def test_zero_duration_rejected(self, student, c172):
        r = _create_log(
            _client(student), **_log_payload(student, c172, duration_minutes=0)
        )
        assert r.status_code == 400

    def test_student_sees_only_own_log(self, student, other_student, coordinator, c172):
        _create_log(_client(coordinator), **_log_payload(student, c172))
        _create_log(_client(coordinator), **_log_payload(other_student, c172))

        r = _client(student).get(f"{API}/flight-logs/")
        assert r.status_code == 200
        ids = {row["student"] for row in r.data["results"]}
        assert ids == {student.id}

    def test_staff_can_filter_by_student(self, coordinator, student, c172):
        _create_log(_client(coordinator), **_log_payload(student, c172))
        r = _client(coordinator).get(
            f"{API}/flight-logs/?student={student.id}"
        )
        assert r.status_code == 200
        assert r.data["count"] == 1


# ---------------------------------------------------------------------------
# Offline capture sync (Sprint 8 task 4)
# ---------------------------------------------------------------------------


class TestOfflineSync:
    def test_sync_creates_offline_entries(self, student, c172):
        payload = _log_payload(student, c172, scenario="XC nav")
        payload["client_uuid"] = str(uuid.uuid4())
        r = _client(student).post(
            f"{API}/flight-logs/sync/", {"entries": [payload]}, format="json"
        )
        assert r.status_code == 200, r.content
        assert len(r.data["created"]) == 1
        assert r.data["failed"] == []
        assert r.data["created"][0]["client_uuid"] == payload["client_uuid"]

    def test_retried_sync_is_idempotent(self, student, c172):
        """The same client_uuid replayed must NOT duplicate the flight."""
        payload = _log_payload(student, c172)
        payload["client_uuid"] = str(uuid.uuid4())
        body = {"entries": [payload]}

        first = _client(student).post(
            f"{API}/flight-logs/sync/", body, format="json"
        )
        assert first.status_code == 200
        assert len(first.data["created"]) == 1

        second = _client(student).post(
            f"{API}/flight-logs/sync/", body, format="json"
        )
        assert second.status_code == 200
        assert second.data["created"] == []
        assert len(second.data["duplicated"]) == 1
        assert second.data["duplicated"][0]["client_uuid"] == payload["client_uuid"]

        list_r = _client(student).get(f"{API}/flight-logs/")
        assert list_r.data["count"] == 1

    def test_sync_marks_source_offline(self, student, c172):
        from aviation.models import FlightLogEntry

        payload = _log_payload(student, c172)
        payload["client_uuid"] = str(uuid.uuid4())
        _client(student).post(
            f"{API}/flight-logs/sync/", {"entries": [payload]}, format="json"
        )
        entry = FlightLogEntry.objects.get(client_uuid=payload["client_uuid"])
        assert entry.source == "offline"

    def test_sync_rejects_non_list_body(self, student):
        r = _client(student).post(
            f"{API}/flight-logs/sync/", {"entries": "nope"}, format="json"
        )
        assert r.status_code == 400


# ---------------------------------------------------------------------------
# Training checks (stage / proficiency / line)
# ---------------------------------------------------------------------------


class TestTrainingChecks:
    def test_staff_records_pass_check(self, coordinator, student, c172):
        r = _client(coordinator).post(
            f"{API}/training-checks/",
            {
                "student": student.id,
                "check_type": "stage",
                "performed_on": _today().isoformat(),
                "result": "pass",
            },
            format="json",
        )
        assert r.status_code == 201, r.content

    def test_fail_without_remarks_rejected(self, coordinator, student):
        r = _client(coordinator).post(
            f"{API}/training-checks/",
            {
                "student": student.id,
                "check_type": "proficiency",
                "performed_on": _today().isoformat(),
                "result": "fail",
                "remarks": "",
            },
            format="json",
        )
        assert r.status_code == 400
        assert "remarks" in str(r.content)

    def test_fail_with_remarks_accepted(self, coordinator, student):
        r = _client(coordinator).post(
            f"{API}/training-checks/",
            {
                "student": student.id,
                "check_type": "line",
                "performed_on": _today().isoformat(),
                "result": "conditional",
                "remarks": "Crosswind landings below standard; remedial dual required.",
            },
            format="json",
        )
        assert r.status_code == 201, r.content


# ---------------------------------------------------------------------------
# E-signatures (Sprint 8 task 3)
# ---------------------------------------------------------------------------


class TestEndorsements:
    def _endorse(self, client, student, **overrides):
        payload = {
            "student": student.id,
            "endorsement_type": "solo",
            "statement": "I endorse {name} for supervised solo on the C172.".format(
                name=student.get_full_name()
            ),
        }
        payload.update(overrides)
        return client.post(f"{API}/endorsements/", payload, format="json")

    def test_instructor_signature_stamps_identity_and_time(self, instructor, student):
        r = self._endorse(_client(instructor), student)
        assert r.status_code == 201, r.content
        assert r.data["instructor"] == instructor.id
        assert r.data["signed_at"]
        assert len(r.data["signature"]) == 64  # sha256 hex
        assert r.data["signature_method"] == "hmac-sha256-v1"
        assert r.data["signature_valid"] is True

    def test_student_cannot_sign(self, student, other_student):
        r = self._endorse(_client(student), other_student)
        assert r.status_code == 403, r.content

    def test_self_endorsement_rejected(self, instructor):
        r = self._endorse(_client(instructor), instructor)
        assert r.status_code == 400
        assert "cannot endorse themselves" in str(r.content)

    def test_signature_is_tamper_evident(self, instructor, student, db):
        """Editing a signed fact behind DRF's back breaks verification."""
        from aviation.models import InstructorEndorsement

        r = self._endorse(_client(instructor), student)
        assert r.status_code == 201
        endorsement = InstructorEndorsement.objects.get(pk=r.data["id"])
        assert endorsement.verify() is True

        # The attack: rewrite history directly in the database.
        InstructorEndorsement.objects.filter(pk=endorsement.pk).update(
            statement="I endorse this student for something they did not do."
        )
        endorsement.refresh_from_db()
        assert endorsement.verify() is False, (
            "A tampered statement must fail signature verification."
        )

    def test_signed_endorsement_is_immutable_via_api(self, instructor, student):
        r = self._endorse(_client(instructor), student)
        assert r.status_code == 201
        pk = r.data["id"]
        edit = _client(instructor).patch(
            f"{API}/endorsements/{pk}/", {"statement": "Rewrite history."},
            format="json",
        )
        assert edit.status_code in (400, 405)  # rejected or no route

    def test_endorsement_locks_the_log_entry(self, instructor, student, c172):
        """After sign-off, the attested entry's facts cannot be edited."""
        from aviation.models import FlightLogEntry

        r = _create_log(_client(student), **_log_payload(student, c172))
        entry_id = r.data["id"]

        sign = _client(instructor).post(
            f"{API}/endorsements/",
            {
                "student": student.id,
                "endorsement_type": "solo",
                "statement": "I attest to this flight.",
                "flight_log": entry_id,
            },
            format="json",
        )
        assert sign.status_code == 201, sign.content

        edit = _client(student).patch(
            f"{API}/flight-logs/{entry_id}/",
            {"duration_minutes": 999},
            format="json",
        )
        assert edit.status_code == 400
        assert "endorsement" in str(edit.content)
        entry = FlightLogEntry.objects.get(pk=entry_id)
        assert entry.duration_minutes == 75

    def test_check_and_log_both_rejected(self, instructor, student, c172):
        log = _create_log(_client(student), **_log_payload(student, c172))
        r = _client(instructor).post(
            f"{API}/endorsements/",
            {
                "student": student.id,
                "endorsement_type": "custom",
                "statement": "Both.",
                "flight_log": log.data["id"],
                "training_check": 1,
            },
            format="json",
        )
        assert r.status_code == 400


# ---------------------------------------------------------------------------
# The single traceable record (Sprint 8 acceptance criterion)
# ---------------------------------------------------------------------------


class TestTrainingRecord:
    def _populate(self, coordinator, student, instructor, c172):
        _create_log(_client(coordinator), **_log_payload(student, c172))
        _create_log(
            _client(coordinator),
            **_log_payload(student, c172, kind="simulator",
                           time_of_day="night", conditions="imc",
                           duration_minutes=30,
                           scenario="Night IMC approaches"),
        )
        _client(coordinator).post(
            f"{API}/training-checks/",
            {
                "student": student.id,
                "check_type": "stage",
                "performed_on": _today().isoformat(),
                "result": "pass",
            },
            format="json",
        )
        _client(instructor).post(
            f"{API}/endorsements/",
            {
                "student": student.id,
                "endorsement_type": "stage_completion",
                "statement": "Stage complete.",
            },
            format="json",
        )

    def test_staff_gets_one_traceable_record(self, coordinator, student, instructor, c172):
        self._populate(coordinator, student, instructor, c172)
        r = _client(coordinator).get(f"{API}/training-records/{student.id}/")
        assert r.status_code == 200, r.content
        body = r.data
        assert body["student"]["id"] == student.id
        assert body["hours"]["total"]["hours"] == 1.75
        assert body["hours"]["total"]["count"] == 2
        assert body["hours"]["by_kind"]["flight"]["hours"] == 1.25
        assert body["hours"]["by_kind"]["simulator"]["hours"] == 0.5
        assert body["hours"]["by_time_of_day"]["night"]["hours"] == 0.5
        assert body["hours"]["by_conditions"]["imc"]["hours"] == 0.5
        assert len(body["entries"]) == 2
        assert len(body["checks"]) == 1
        assert len(body["endorsements"]) == 1
        assert body["signature_status"]["all_valid"] is True

    def test_hours_grouped_by_type(self, coordinator, student, instructor, c172):
        self._populate(coordinator, student, instructor, c172)
        r = _client(coordinator).get(f"{API}/training-records/{student.id}/")
        by_type = {row["code"]: row["hours"] for row in r.data["hours"]["by_type"]}
        assert by_type == {"C172": 1.75}

    def test_student_reads_own_record(self, student, instructor, c172):
        self._populate(instructor, student, instructor, c172)
        r = _client(student).get(f"{API}/training-records/{student.id}/")
        assert r.status_code == 200
        assert r.data["student"]["id"] == student.id

    def test_student_cannot_read_someone_elses_record(self, other_student, student, instructor, c172):
        self._populate(instructor, student, instructor, c172)
        r = _client(other_student).get(f"{API}/training-records/{student.id}/")
        assert r.status_code == 403, r.content

    def test_record_surfaces_tampered_signature(self, coordinator, student, instructor, c172):
        """The record must report signature integrity, not hide a breach."""
        from aviation.models import InstructorEndorsement

        self._populate(coordinator, student, instructor, c172)
        InstructorEndorsement.objects.update(statement="Tampered in place.")
        r = _client(coordinator).get(f"{API}/training-records/{student.id}/")
        assert r.data["signature_status"]["all_valid"] is False
        assert r.data["signature_status"]["invalid"] == 1
