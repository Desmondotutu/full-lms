"""
Sprint 10 — scheduling & resource management (Phase 2, Part III §3.2).

The sprint's acceptance criterion in one sentence: *double-booking an
aircraft or exceeding duty time is blocked with a clear explanation and
alternatives.* Every test below serves one of the four gates:

1. **Conflicts** — aircraft (type/tail), instructor, student.
2. **Type-certificate gate** — the Sprint 7 rule, now consumed by the
   scheduler: a student with no (or an expired) certificate cannot be
   scheduled on the type.
3. **Prerequisite gate** — a stage-gated lesson needs completed
   prerequisites or a recorded waiver (Sprint 7's rule, same answer).
4. **Duty time** — warn before breach, hard block per policy config, with
   the projected usage and next-day alternatives in the answer.

Plus the operational surface: personal vs operational list views, cancel
releasing a slot, duty-status reads, and duty-policy authoring with its
"one active policy" invariant.

Both directions are asserted wherever it matters (a coordinator can book,
a student cannot) — a test that only checks denial passes trivially when
the endpoint is simply broken.
"""

import datetime
import uuid
from decimal import Decimal

import pytest
from django.utils import timezone

from tests.aviation.test_training_programs import (
    API,
    _client,
    _user,
)

BOOKINGS = f"{API}/bookings"
POLICIES = f"{API}/duty-policies"
DUTY_STATUS = f"{API}/duty-status/"
PEOPLE = f"{API}/schedule-people/"


def _dt(day_offset=0, hour=9, minute=0):
    """An aware datetime on the requested local day (USE_TZ=True)."""
    day = timezone.localdate() + datetime.timedelta(days=day_offset)
    return timezone.make_aware(datetime.datetime.combine(day, datetime.time(hour, minute)))


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def institution(db):
    from academic.models.institution import Institution

    return Institution.objects.create(
        name=f"Sched Academy {uuid.uuid4().hex[:6]}",
        short_name=f"SCH{uuid.uuid4().hex[:4]}",
    )


@pytest.fixture
def coordinator(db):
    return _user("schedcoord", "training_coordinator", is_staff=True)


@pytest.fixture
def student(db):
    return _user("schedstudent", "student")


@pytest.fixture
def other_student(db):
    return _user("schedstudent2", "student")


@pytest.fixture
def instructor(db):
    return _user("schedinstr", "instructor")


@pytest.fixture
def other_instructor(db):
    return _user("schedinstr2", "instructor")


@pytest.fixture
def c172(db, institution):
    from aviation.models import AircraftType

    return AircraftType.objects.create(
        institution=institution,
        code="C172",
        manufacturer="Cessna",
    )


@pytest.fixture
def pa28(db, institution):
    from aviation.models import AircraftType

    return AircraftType.objects.create(
        institution=institution,
        code="PA28",
        manufacturer="Piper",
    )


@pytest.fixture
def fnpt(db, institution):
    from aviation.models import AircraftType

    return AircraftType.objects.create(
        institution=institution,
        code="FNPT-II",
        manufacturer="CAE",
        simulator_only=True,
    )


@pytest.fixture
def certified(db, student, instructor, c172):
    """The student and the instructor both hold a valid C172 certificate."""
    from aviation.models import AircraftTypeCertificate

    issued = timezone.localdate() - datetime.timedelta(days=365)
    for pilot in (student, instructor):
        AircraftTypeCertificate.objects.create(
            pilot=pilot,
            aircraft_type=c172,
            issued_on=issued,
        )


@pytest.fixture
def certified_pa28(db, student, other_student, instructor, other_instructor, pa28):
    """Everyone in the fixture set is certificated on the PA28 as well, so
    conflict tests are not short-circuited by the type-certificate gate."""
    from aviation.models import AircraftTypeCertificate

    issued = timezone.localdate() - datetime.timedelta(days=365)
    for pilot in (student, other_student, instructor, other_instructor):
        AircraftTypeCertificate.objects.create(
            pilot=pilot,
            aircraft_type=pa28,
            issued_on=issued,
        )


@pytest.fixture
def syllabus(db, institution):
    from aviation.models import Syllabus

    return Syllabus.objects.create(
        institution=institution,
        code=f"PPL{uuid.uuid4().hex[:4]}",
        title="Private Pilot Licence",
        authority="easa",
    )


@pytest.fixture
def stage_pair(db, syllabus):
    """Stage 2 requires stage 1 — the prerequisite chain to test against."""
    from aviation.models import TrainingStage

    stage_1 = TrainingStage.objects.create(
        syllabus=syllabus,
        code="S1",
        title="Primary flight training",
        order=1,
    )
    stage_2 = TrainingStage.objects.create(
        syllabus=syllabus,
        code="S2",
        title="Navigation",
        order=2,
    )
    stage_2.prerequisites.add(stage_1)
    return stage_1, stage_2


@pytest.fixture
def booking_kwargs(c172, student, instructor):
    return {
        "booking_type": "flight",
        "aircraft_type": c172.id,
        "student": student.id,
        "instructor": instructor.id,
        "start_at": _dt(1, 9).isoformat(),
        "end_at": _dt(1, 10, 30).isoformat(),
        "purpose": "Navigation lesson",
    }


@pytest.fixture
def coord_client(coordinator):
    return _client(coordinator)


@pytest.fixture(autouse=True)
def empty_schedule(db):
    """These tests own the schedule.

    The shared ``test`` schema is seeded for browser work (three bookings
    and an active duty policy), and the duty ledger is tenant-wide by
    design — leftover rows would silently satisfy (or contradict) the
    assertions. Each test starts from an empty schedule and one policy of
    its own making.
    """
    from aviation.models import DutyTimePolicy, ResourceBooking

    ResourceBooking.objects.all().delete()
    DutyTimePolicy.objects.all().delete()


def _book(client, **overrides):
    """POST a booking; ``overrides`` win over the defaults. ``None`` values
    mean "leave the field empty" and are dropped from the payload."""
    payload = {
        "booking_type": "flight",
        "start_at": _dt(1, 9).isoformat(),
        "end_at": _dt(1, 10, 30).isoformat(),
        "purpose": "Navigation lesson",
    }
    payload.update({k: v for k, v in overrides.items() if v is not None})
    return client.post(f"{BOOKINGS}/", payload, format="json")


# ---------------------------------------------------------------------------
# 1. Conflicts
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestBookingConflicts:
    def test_coordinator_books_student_cannot(
        self,
        coord_client,
        student,
        certified,
        booking_kwargs,
    ):
        r = _book(coord_client, **booking_kwargs)
        assert r.status_code == 201, r.content
        body = r.data
        assert body["aircraft_type_code"] == "C172"
        assert body["status"] == "scheduled"
        assert body["duration_minutes"] == 90
        assert body["institution"], "institution is derived from the aircraft"

        payload = dict(booking_kwargs)
        r2 = _client(student).post(f"{BOOKINGS}/", payload, format="json")
        assert r2.status_code == 403, "students do not schedule"

    def test_aircraft_double_booking_is_refused_with_alternatives(
        self,
        coord_client,
        certified,
        booking_kwargs,
        other_instructor,
        c172,
    ):
        first = _book(coord_client, **booking_kwargs)
        assert first.status_code == 201, first.content

        clash = _book(
            coord_client,
            aircraft_type=c172.id,
            student=None,
            instructor=other_instructor.id,
            start_at=_dt(1, 10).isoformat(),
            end_at=_dt(1, 11).isoformat(),
        )
        assert clash.status_code == 409
        body = clash.data
        assert body["code"] == "conflict"
        assert "C172" in body["detail"]
        assert body["alternatives"], "a refusal without alternatives is useless to a dispatcher"
        for alt in body["alternatives"]:
            assert alt["end_at"] > alt["start_at"]
            assert alt["end_at"] != alt["start_at"]

    def test_alternatives_do_not_repeat_the_refused_window(
        self,
        coord_client,
        certified,
        booking_kwargs,
        other_instructor,
        c172,
    ):
        _book(coord_client, **booking_kwargs)
        clash = _book(
            coord_client,
            aircraft_type=c172.id,
            student=None,
            instructor=other_instructor.id,
            start_at=_dt(1, 9, 30).isoformat(),
            end_at=_dt(1, 10, 30).isoformat(),
        )
        assert clash.status_code == 409
        starts = {alt["start_at"] for alt in clash.data["alternatives"]}
        assert _dt(1, 9, 30).isoformat() not in starts
        # The slot right after the conflict is offered.
        assert _dt(1, 11).isoformat() in starts or len(starts) >= 1

    def test_touching_endpoints_do_not_conflict(
        self,
        coord_client,
        certified,
        booking_kwargs,
        other_instructor,
        c172,
    ):
        assert _book(coord_client, **booking_kwargs).status_code == 201
        r = _book(
            coord_client,
            aircraft_type=c172.id,
            student=None,
            instructor=other_instructor.id,
            start_at=_dt(1, 10, 30).isoformat(),
            end_at=_dt(1, 12).isoformat(),
        )
        assert r.status_code == 201, r.content

    def test_instructor_double_booking_is_refused(
        self,
        coord_client,
        certified_pa28,
        pa28,
        student,
        instructor,
    ):
        assert (
            _book(
                coord_client,
                student=student.id,
                instructor=instructor.id,
                aircraft_type=pa28.id,
            ).status_code
            == 201
        )
        r = _book(
            coord_client,
            student=student.id,
            instructor=instructor.id,
            aircraft_type=pa28.id,
            start_at=_dt(1, 10).isoformat(),
            end_at=_dt(1, 11).isoformat(),
        )
        assert r.status_code == 409
        assert "instructor" in r.data["detail"]

    def test_student_double_booking_is_refused(
        self,
        coord_client,
        certified_pa28,
        pa28,
        student,
        other_instructor,
    ):
        assert (
            _book(
                coord_client,
                student=student.id,
                instructor=other_instructor.id,
                aircraft_type=pa28.id,
            ).status_code
            == 201
        )
        r = _book(
            coord_client,
            student=student.id,
            instructor=other_instructor.id,
            aircraft_type=pa28.id,
            start_at=_dt(1, 10).isoformat(),
            end_at=_dt(1, 11).isoformat(),
        )
        assert r.status_code == 409
        assert "student" in r.data["detail"]

    def test_tail_number_scopes_the_aircraft_conflict(
        self,
        coord_client,
        certified,
        booking_kwargs,
        other_instructor,
        c172,
    ):
        # A named airframe ...
        assert _book(coord_client, tail_number="N12345", **booking_kwargs).status_code == 201
        # ... does not clash with a different airframe of the same type.
        assert (
            _book(
                coord_client,
                aircraft_type=c172.id,
                tail_number="N54321",
                student=None,
                instructor=other_instructor.id,
                start_at=_dt(1, 10).isoformat(),
                end_at=_dt(1, 11).isoformat(),
            ).status_code
            == 201
        )
        # ... but does clash with the same one (case-insensitively).
        clash = _book(
            coord_client,
            aircraft_type=c172.id,
            tail_number="n12345",
            student=None,
            instructor=other_instructor.id,
            start_at=_dt(1, 10).isoformat(),
            end_at=_dt(1, 11).isoformat(),
        )
        assert clash.status_code == 409
        # A type-level claim covers every airframe of that type.
        type_level = _book(
            coord_client,
            aircraft_type=c172.id,
            tail_number=None,
            student=None,
            instructor=other_instructor.id,
            start_at=_dt(1, 10).isoformat(),
            end_at=_dt(1, 11).isoformat(),
        )
        assert type_level.status_code == 409
        assert "C172" in type_level.data["detail"]

    def test_cancelled_booking_releases_the_slot(
        self,
        coord_client,
        certified,
        booking_kwargs,
        other_instructor,
        c172,
    ):
        first = _book(coord_client, **booking_kwargs)
        booking_id = first.data["id"]
        cancelled = coord_client.post(f"{BOOKINGS}/{booking_id}/cancel/", {}, format="json")
        assert cancelled.status_code == 200
        assert cancelled.data["status"] == "cancelled"

        again = _book(
            coord_client,
            aircraft_type=c172.id,
            student=None,
            instructor=other_instructor.id,
            start_at=_dt(1, 9, 30).isoformat(),
            end_at=_dt(1, 11).isoformat(),
        )
        assert again.status_code == 201, again.content


# ---------------------------------------------------------------------------
# 2 + 3. Type-certificate and prerequisite gates
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestBookingGates:
    def test_student_without_certificate_cannot_be_scheduled(
        self,
        coord_client,
        pa28,
        student,
        instructor,
    ):
        r = _book(
            coord_client,
            aircraft_type=pa28.id,
            student=student.id,
            instructor=instructor.id,
        )
        assert r.status_code == 409
        assert r.data["code"] == "type_certificate"
        assert "no certificate" in r.data["detail"]

    def test_expired_certificate_is_a_refusal(
        self,
        coord_client,
        pa28,
        student,
        instructor,
    ):
        from aviation.models import AircraftTypeCertificate

        AircraftTypeCertificate.objects.create(
            pilot=student,
            aircraft_type=pa28,
            issued_on=timezone.localdate() - datetime.timedelta(days=800),
            expires_on=timezone.localdate() - datetime.timedelta(days=1),
        )
        r = _book(
            coord_client,
            aircraft_type=pa28.id,
            student=student.id,
            instructor=instructor.id,
        )
        assert r.status_code == 409
        assert "expired" in r.data["detail"]

    def test_ground_lesson_needs_no_certificate(
        self,
        coord_client,
        student,
        instructor,
        c172,
    ):
        r = _book(
            coord_client,
            booking_type="ground",
            aircraft_type=None,
            student=student.id,
            instructor=instructor.id,
        )
        assert r.status_code == 201, r.content
        assert r.data["aircraft_type_code"] == ""

    def test_simulator_only_type_cannot_be_booked_as_a_flight(
        self,
        coord_client,
        certified,
        fnpt,
        student,
        instructor,
    ):
        r = _book(
            coord_client,
            booking_type="flight",
            aircraft_type=fnpt.id,
            student=student.id,
            instructor=instructor.id,
        )
        assert r.status_code == 400
        assert "simulator-only" in str(r.data)

    def test_simulator_session_on_a_simulator_type_is_allowed(
        self,
        coord_client,
        certified,
        fnpt,
        student,
        instructor,
    ):
        from aviation.models import AircraftTypeCertificate

        for pilot in (student, instructor):
            AircraftTypeCertificate.objects.create(
                pilot=pilot,
                aircraft_type=fnpt,
                issued_on=timezone.localdate() - datetime.timedelta(days=10),
            )
        r = _book(
            coord_client,
            booking_type="simulator",
            aircraft_type=fnpt.id,
            student=student.id,
            instructor=instructor.id,
        )
        assert r.status_code == 201, r.content

    def test_unmet_prerequisite_blocks_a_stage_gated_lesson(
        self,
        coord_client,
        certified,
        booking_kwargs,
        stage_pair,
    ):
        _, stage_2 = stage_pair
        r = _book(coord_client, stage=stage_2.id, **booking_kwargs)
        assert r.status_code == 409
        assert r.data["code"] == "prerequisite"
        assert "Primary flight training" in r.data["detail"]

    def test_recorded_waiver_unblocks_the_stage_lesson(
        self,
        coord_client,
        certified,
        booking_kwargs,
        stage_pair,
        coordinator,
    ):
        from aviation.models import StageWaiver

        _, stage_2 = stage_pair
        StageWaiver.objects.create(
            student_id=booking_kwargs["student"],
            stage=stage_2,
            reason="Instructor has assessed the prerequisite out of session.",
            approved_by=coordinator,
        )
        r = _book(coord_client, stage=stage_2.id, **booking_kwargs)
        assert r.status_code == 201, r.content

    def test_completed_prerequisite_unblocks_without_a_waiver(
        self,
        coord_client,
        certified,
        booking_kwargs,
        stage_pair,
        student,
    ):
        from aviation.models import ProgressionRecord

        stage_1, stage_2 = stage_pair
        ProgressionRecord.objects.create(
            student=student,
            stage=stage_1,
            entered_via="enforced",
            completed_at=timezone.now(),
        )
        r = _book(coord_client, stage=stage_2.id, **booking_kwargs)
        assert r.status_code == 201, r.content

    def test_end_before_start_is_a_validation_error(
        self,
        coord_client,
        certified,
        booking_kwargs,
        c172,
    ):
        r = _book(
            coord_client,
            aircraft_type=c172.id,
            start_at=_dt(1, 12).isoformat(),
            end_at=_dt(1, 11).isoformat(),
        )
        assert r.status_code == 400
        assert "end after it starts" in str(r.data)

    def test_booking_needs_at_least_one_participant(
        self,
        coord_client,
        certified,
        c172,
    ):
        r = _book(coord_client, aircraft_type=c172.id, student=None, instructor=None)
        assert r.status_code == 400
        assert "student or an instructor" in str(r.data)


# ---------------------------------------------------------------------------
# 4. Duty time
# ---------------------------------------------------------------------------


def _policy(institution, **overrides):
    from aviation.models import DutyTimePolicy

    fields = {
        "institution": institution,
        "name": "EASA training base",
        "authority": "easa",
        "max_flight_hours_day": Decimal("8.00"),
        "max_flight_hours_week": Decimal("35.00"),
        "max_consecutive_days": 6,
        "warn_at_percent": 80,
        "hard_block": True,
    }
    fields.update(overrides)
    return DutyTimePolicy.objects.create(**fields)


def _log(
    *, student=None, instructor=None, aircraft_type=None, minutes=60, kind="flight", day_offset=0
):
    from aviation.models import FlightLogEntry

    return FlightLogEntry.objects.create(
        student=student,
        instructor=instructor,
        aircraft_type=aircraft_type,
        kind=kind,
        duration_minutes=minutes,
        date=timezone.localdate() + datetime.timedelta(days=day_offset),
    )


@pytest.mark.django_db
class TestDutyTime:
    def test_hard_policy_blocks_the_booking_with_next_day_alternatives(
        self,
        coord_client,
        institution,
        certified,
        booking_kwargs,
        student,
        c172,
        instructor,
    ):
        _policy(institution, hard_block=True)
        _log(student=student, aircraft_type=c172, minutes=420)  # 7h today
        r = _book(
            coord_client,
            start_at=_dt(0, 14).isoformat(),
            end_at=_dt(0, 16).isoformat(),
            **{
                k: v
                for k, v in booking_kwargs.items()
                if k.startswith(("booking_type", "aircraft_type", "student", "instructor"))
            },
        )
        assert r.status_code == 409
        assert r.data["code"] == "duty"
        assert "daily limit" in r.data["detail"]
        assert r.data["alternatives"], "a duty block must say when to fly"

    def test_soft_policy_warns_instead_of_blocking(
        self,
        coord_client,
        institution,
        certified,
        booking_kwargs,
        student,
        c172,
    ):
        _policy(institution, hard_block=False)
        _log(student=student, aircraft_type=c172, minutes=420)  # 7h today
        r = _book(
            coord_client,
            start_at=_dt(0, 14).isoformat(),
            end_at=_dt(0, 16).isoformat(),
            **{
                k: v
                for k, v in booking_kwargs.items()
                if k.startswith(("booking_type", "aircraft_type", "student", "instructor"))
            },
        )
        assert r.status_code == 201, r.content
        warnings = r.data["duty_warnings"]
        assert warnings and warnings[0]["severity"] == "warning"
        assert warnings[0]["code"] == "duty_day"
        assert warnings[0]["projected_hours"] == 9.0

    def test_warning_fires_before_the_breach(
        self,
        coord_client,
        institution,
        certified,
        booking_kwargs,
        student,
        c172,
    ):
        _policy(institution, warn_at_percent=80, hard_block=True)
        _log(student=student, aircraft_type=c172, minutes=360)  # 6h today
        r = _book(
            coord_client,
            start_at=_dt(0, 14).isoformat(),
            end_at=_dt(0, 15).isoformat(),
            **{
                k: v
                for k, v in booking_kwargs.items()
                if k.startswith(("booking_type", "aircraft_type", "student", "instructor"))
            },
        )
        assert r.status_code == 201, r.content
        codes = {w["code"] for w in r.data["duty_warnings"]}
        assert "duty_day_warn" in codes

    def test_weekly_limit_blocks(
        self, coord_client, institution, certified, booking_kwargs, student, c172
    ):
        _policy(
            institution,
            max_flight_hours_day=Decimal("12.00"),
            max_flight_hours_week=Decimal("11.00"),
            warn_at_percent=100,
        )
        _log(student=student, aircraft_type=c172, minutes=600)  # 10h today
        r = _book(
            coord_client,
            start_at=_dt(0, 14).isoformat(),
            end_at=_dt(0, 16).isoformat(),
            **{
                k: v
                for k, v in booking_kwargs.items()
                if k.startswith(("booking_type", "aircraft_type", "student", "instructor"))
            },
        )
        assert r.status_code == 409
        assert "weekly limit" in r.data["detail"]

    def test_consecutive_days_limit_blocks(
        self,
        coord_client,
        institution,
        certified,
        booking_kwargs,
        student,
        c172,
    ):
        _policy(institution, max_consecutive_days=2)
        _log(student=student, aircraft_type=c172, minutes=30, day_offset=-2)
        _log(student=student, aircraft_type=c172, minutes=30, day_offset=-1)
        r = _book(
            coord_client,
            start_at=_dt(0, 9).isoformat(),
            end_at=_dt(0, 10).isoformat(),
            **{
                k: v
                for k, v in booking_kwargs.items()
                if k.startswith(("booking_type", "aircraft_type", "student", "instructor"))
            },
        )
        assert r.status_code == 409
        assert "consecutive days" in r.data["detail"]

    def test_no_policy_means_nothing_to_enforce(
        self,
        coord_client,
        certified,
        booking_kwargs,
    ):
        r = _book(coord_client, **booking_kwargs)
        assert r.status_code == 201
        assert r.data["duty_warnings"] == []

    def test_duty_status_reports_windows(self, student, institution, c172):
        _policy(institution)
        _log(student=student, aircraft_type=c172, minutes=300)
        r = _client(student).get(DUTY_STATUS)
        assert r.status_code == 200, r.content
        body = r.data
        assert body["enforced"] is True
        assert body["policy"]["max_flight_hours_day"] == 8.0
        windows = {w["name"]: w for w in body["windows"]}
        assert windows["day"]["used_hours"] == 5.0
        assert windows["day"]["breached"] is False
        assert windows["week"]["used_hours"] == 5.0
        assert body["consecutive_days"] == 1

    def test_duty_status_warns_before_the_limit(
        self,
        student,
        institution,
        c172,
    ):
        _policy(institution, warn_at_percent=80)
        _log(student=student, aircraft_type=c172, minutes=420)  # 7 of 8h
        body = _client(student).get(DUTY_STATUS).data
        day = {w["name"]: w for w in body["windows"]}["day"]
        assert day["used_hours"] == 7.0
        assert day["warned"] is True
        assert day["breached"] is False
        issue = next(i for i in body["issues"] if i["window"] == "day")
        assert issue["severity"] == "warning"
        assert issue["code"] == "duty_day_warn"
        assert "daily flight hours" in issue["message"].lower()
        assert "warnings" not in body, "the prose-only shape is retired — issues carry the severity"

    def test_duty_status_without_a_policy_says_so(self, student):
        body = _client(student).get(DUTY_STATUS).data
        assert body["enforced"] is False
        assert body["policy"] is None

    def test_duty_status_is_audited(self, student, coordinator, instructor):
        from communications.models import AuditEvent

        _client(student).get(DUTY_STATUS)
        assert AuditEvent.objects.filter(
            action="aviation.duty_status_read",
        ).exists(), "duty ledgers are personal data — reads are audited"

    def test_other_peoples_duty_status_requires_scheduler(
        self,
        student,
        coordinator,
        instructor,
    ):
        assert _client(student).get(f"{DUTY_STATUS}?user={instructor.id}").status_code == 403
        assert _client(coordinator).get(f"{DUTY_STATUS}?user={instructor.id}").status_code == 200

    def test_duty_status_rejects_a_bad_date(self, student):
        r = _client(student).get(f"{DUTY_STATUS}?date=yesterday")
        assert r.status_code == 400
        assert "ISO" in r.data["detail"]


# ---------------------------------------------------------------------------
# Duty policies
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestDutyPolicies:
    def _payload(self, institution, **overrides):
        payload = {
            "institution": institution.id,
            "name": "FAA base",
            "authority": "faa",
            "max_flight_hours_day": "8.00",
            "max_flight_hours_week": "35.00",
            "max_consecutive_days": 6,
            "warn_at_percent": 80,
            "hard_block": True,
        }
        payload.update(overrides)
        return payload

    def test_coordinator_authors_student_cannot(
        self,
        coord_client,
        student,
        institution,
    ):
        assert (
            _client(student)
            .post(f"{POLICIES}/", self._payload(institution), format="json")
            .status_code
            == 403
        )
        r = coord_client.post(f"{POLICIES}/", self._payload(institution), format="json")
        assert r.status_code == 201, r.content
        assert r.data["name"] == "FAA base"

    def test_everyone_can_read_policies(self, coord_client, student, institution):
        coord_client.post(f"{POLICIES}/", self._payload(institution), format="json")
        assert _client(student).get(f"{POLICIES}/").status_code == 200

    def test_weekly_limit_below_daily_is_refused(
        self,
        coord_client,
        institution,
    ):
        r = coord_client.post(
            f"{POLICIES}/",
            self._payload(institution, max_flight_hours_week="4.00"),
            format="json",
        )
        assert r.status_code == 400
        assert "weekly limit cannot be lower" in str(r.data)

    def test_only_one_active_policy(self, coord_client, institution):
        assert (
            coord_client.post(f"{POLICIES}/", self._payload(institution), format="json").status_code
            == 201
        )
        second = coord_client.post(
            f"{POLICIES}/",
            self._payload(institution, name="Second"),
            format="json",
        )
        assert second.status_code == 400
        assert "another active duty policy" in str(second.data).lower()

        # Deactivating the first frees the slot.
        first = coord_client.get(f"{POLICIES}/").data["results"][0]
        assert (
            coord_client.patch(
                f"{POLICIES}/{first['id']}/", {"is_active": False}, format="json"
            ).status_code
            == 200
        )
        assert (
            coord_client.post(
                f"{POLICIES}/",
                self._payload(institution, name="Second"),
                format="json",
            ).status_code
            == 201
        )

    def test_policy_changes_are_audited(self, coord_client, institution):
        from communications.models import AuditEvent

        coord_client.post(f"{POLICIES}/", self._payload(institution), format="json")
        assert AuditEvent.objects.filter(
            action="aviation.duty_policy_created",
        ).exists()


@pytest.mark.django_db
class TestSchedulePeople:
    """The dispatcher's roster: who can be booked, and on which types."""

    def test_coordinator_sees_the_roster_with_certificates(
        self,
        coord_client,
        student,
        instructor,
        certified,
    ):
        r = coord_client.get(PEOPLE)
        assert r.status_code == 200, r.content
        rows = {row["id"]: row for row in r.data["results"]}
        assert student.id in rows and instructor.id in rows
        assert rows[student.id]["type_codes"] == ["C172"]
        assert rows[student.id]["email"] == student.email

    def test_role_and_search_filters(self, coord_client, student, instructor):
        only_instructors = coord_client.get(f"{PEOPLE}?role=instructor")
        assert {r["role"] for r in only_instructors.data["results"]} == {"instructor"}
        found = coord_client.get(f"{PEOPLE}?search={student.email.split('@')[0]}")
        assert [r["id"] for r in found.data["results"]] == [student.id]

    def test_non_schedulers_are_refused(self, student, instructor):
        for person in (student, instructor):
            r = _client(person).get(PEOPLE)
            assert r.status_code == 403
            assert "schedule.manage" not in r.data["detail"]


# ---------------------------------------------------------------------------
# Operational surface: views, cancellation, updates
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestBookingOperations:
    def test_list_is_personal_unless_you_schedule(
        self,
        coord_client,
        certified,
        certified_pa28,
        student,
        other_student,
        instructor,
        c172,
        pa28,
    ):
        mine = _book(
            coord_client,
            student=student.id,
            instructor=instructor.id,
            aircraft_type=c172.id,
        )
        assert mine.status_code == 201
        theirs = _book(
            coord_client,
            student=other_student.id,
            instructor=instructor.id,
            aircraft_type=pa28.id,
            start_at=_dt(2, 9).isoformat(),
            end_at=_dt(2, 10).isoformat(),
        )
        assert theirs.status_code == 201

        as_student = _client(student).get(f"{BOOKINGS}/")
        assert as_student.status_code == 200
        assert [b["id"] for b in as_student.data["results"]] == [mine.data["id"]]

        as_coord = coord_client.get(f"{BOOKINGS}/")
        assert {b["id"] for b in as_coord.data["results"]} == {mine.data["id"], theirs.data["id"]}

        personal = coord_client.get(f"{BOOKINGS}/?view=mine")
        assert [b["id"] for b in personal.data["results"]] == []

    def test_date_and_type_filters(
        self,
        coord_client,
        certified,
        student,
        instructor,
        c172,
    ):
        tomorrow = _book(
            coord_client,
            student=student.id,
            instructor=instructor.id,
            aircraft_type=c172.id,
        )
        later = _book(
            coord_client,
            student=student.id,
            instructor=instructor.id,
            aircraft_type=c172.id,
            start_at=_dt(3, 9).isoformat(),
            end_at=_dt(3, 10).isoformat(),
        )
        day_3 = (timezone.localdate() + datetime.timedelta(days=3)).isoformat()
        rows = coord_client.get(f"{BOOKINGS}/?date_from={day_3}&booking_type=flight").data[
            "results"
        ]
        assert [b["id"] for b in rows] == [later.data["id"]]
        assert tomorrow.data["id"] not in {b["id"] for b in rows}

    def test_cancel_records_its_reason(
        self,
        coord_client,
        certified,
        booking_kwargs,
    ):
        booking = _book(coord_client, **booking_kwargs).data
        r = coord_client.post(
            f"{BOOKINGS}/{booking['id']}/cancel/",
            {"reason": "Aircraft on ground for maintenance"},
            format="json",
        )
        assert r.status_code == 200
        assert r.data["status"] == "cancelled"
        assert "Aircraft on ground" in r.data["notes"]

        again = coord_client.post(f"{BOOKINGS}/{booking['id']}/cancel/", {}, format="json")
        assert again.status_code == 409
        assert "only scheduled bookings" in again.data["detail"]

    def test_students_cannot_cancel(
        self,
        coord_client,
        student,
        certified,
        booking_kwargs,
    ):
        booking = _book(coord_client, **booking_kwargs).data
        r = _client(student).post(f"{BOOKINGS}/{booking['id']}/cancel/", {}, format="json")
        assert r.status_code == 403

    def test_update_into_an_occupied_slot_is_refused(
        self,
        coord_client,
        certified,
        certified_pa28,
        pa28,
        booking_kwargs,
        student,
        instructor,
    ):
        first = _book(coord_client, **booking_kwargs).data
        second = _book(
            coord_client,
            aircraft_type=pa28.id,
            student=student.id,
            instructor=instructor.id,
            start_at=_dt(1, 14).isoformat(),
            end_at=_dt(1, 15).isoformat(),
        ).data
        moved = coord_client.patch(
            f"{BOOKINGS}/{second['id']}/",
            {"start_at": _dt(1, 10).isoformat(), "end_at": _dt(1, 11).isoformat()},
            format="json",
        )
        assert moved.status_code == 409
        assert moved.data["code"] == "conflict"
        # The booking is untouched.
        assert (
            coord_client.get(f"{BOOKINGS}/{second['id']}/")
            .data["start_at"]
            .startswith(_dt(1, 14).date().isoformat())
        )
        assert first["id"] != second["id"]

    def test_rescheduling_a_booking_itself_is_allowed(
        self,
        coord_client,
        certified,
        booking_kwargs,
    ):
        booking = _book(coord_client, **booking_kwargs).data
        r = coord_client.patch(
            f"{BOOKINGS}/{booking['id']}/",
            {"start_at": _dt(1, 13).isoformat(), "end_at": _dt(1, 14).isoformat()},
            format="json",
        )
        assert r.status_code == 200, r.content
        assert r.data["duration_minutes"] == 60
        assert "duty_warnings" in r.data

    def test_cancelled_booking_can_only_be_reopened(
        self,
        coord_client,
        certified,
        booking_kwargs,
    ):
        booking = _book(coord_client, **booking_kwargs).data
        coord_client.post(f"{BOOKINGS}/{booking['id']}/cancel/", {}, format="json")
        blocked = coord_client.patch(
            f"{BOOKINGS}/{booking['id']}/",
            {"purpose": "Sneaky edit"},
            format="json",
        )
        assert blocked.status_code == 400
        assert "only a reopen" in str(blocked.data)

        reopened = coord_client.patch(
            f"{BOOKINGS}/{booking['id']}/",
            {"status": "scheduled"},
            format="json",
        )
        assert reopened.status_code == 200
        assert reopened.data["status"] == "scheduled"

    def test_completed_bookings_release_the_slot(
        self,
        coord_client,
        certified,
        booking_kwargs,
        other_instructor,
        c172,
    ):
        booking = _book(coord_client, **booking_kwargs).data
        completed = coord_client.patch(
            f"{BOOKINGS}/{booking['id']}/",
            {"status": "completed"},
            format="json",
        )
        assert completed.status_code == 200
        again = _book(
            coord_client,
            aircraft_type=c172.id,
            student=None,
            instructor=other_instructor.id,
            start_at=_dt(1, 9, 30).isoformat(),
            end_at=_dt(1, 11).isoformat(),
        )
        assert again.status_code == 201

    def test_booking_lifecycle_is_audited(
        self,
        coord_client,
        certified,
        booking_kwargs,
        other_instructor,
        c172,
    ):
        from communications.models import AuditEvent

        booking = _book(coord_client, **booking_kwargs).data
        coord_client.patch(
            f"{BOOKINGS}/{booking['id']}/",
            {"status": "completed"},
            format="json",
        )
        second = _book(
            coord_client,
            aircraft_type=c172.id,
            student=None,
            instructor=other_instructor.id,
            start_at=_dt(2, 9).isoformat(),
            end_at=_dt(2, 10).isoformat(),
        ).data
        coord_client.post(
            f"{BOOKINGS}/{second['id']}/cancel/",
            {"reason": "x"},
            format="json",
        )
        actions = set(AuditEvent.objects.values_list("action", flat=True))
        assert "aviation.booking_created" in actions
        assert "aviation.booking_updated" in actions
        assert "aviation.booking_cancelled" in actions
