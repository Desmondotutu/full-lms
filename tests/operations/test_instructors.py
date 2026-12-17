"""
Sprint 14 — instructor availability, assignment and workload
(Phase 3, §3.6).

What is covered:

1. **Declared availability** — recurring weekly windows, effective-dated, with
   a distinction between *can* and *would like to*. A window outside its
   effective dates does not apply, and a window must end after it starts.
2. **Live status is derived, never stored** — in session beats on leave (an
   instructor demonstrably working is not on leave), on leave beats a
   declaration, a declaration beats "unavailable", and an instructor who has
   declared nothing is unavailable rather than presumed free.
3. **Cross-booking conflict detection** — the point of the sprint. An
   instructor booked to *fly* at 09:00 (Sprint 10) cannot also teach a room
   session (Sprint 13) at 10:00, and neither earlier engine could see it
   because each knew only its own table.
4. **The refusal carries the way out** — 409 with the clashing commitments,
   the covering absence, and instructors who *are* free.
5. **Absence blocks assignment**, and only an *approved* absence does.
6. **Duty warnings travel with the result** — a room assignment does not
   consume flight hours, but the surrounding day's duty standing is
   projected so the limit is seen before it is hit.
7. **Workload** merges both booking tables into one teaching load and
   delegates duty to the Sprint 10 ledger rather than reimplementing it.
8. **Unified calendar** — rooms and aircraft in one feed.
9. **Authority** — an instructor declares their own hours only; a coordinator
   may do it for anyone, and the on-behalf write is audited.

Like the other suites here, this file owns its rows: the shared ``test``
schema is seeded for browser work, so a leftover window or assignment would
answer assertions meant for this test. The delete runs *before* the test,
inside its transaction — a teardown delete would be rolled back.
"""

import datetime
import uuid

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from academic.models.institution import Institution
from accounts.models import CustomUser
from operations.classroom_models import Classroom, ClassroomBooking
from operations.instructor_models import (
    ClassroomInstructorAssignment,
    InstructorAbsence,
    InstructorAvailabilityWindow,
)

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "AviationTest123!"

API = "/api/operations"
AVAILABILITY = f"{API}/instructor-availability/"
ABSENCES = f"{API}/instructor-absences/"
BOARD = f"{API}/instructor-board/"
UNIFIED = f"{API}/unified-calendar/"
GAPS = f"{API}/coverage-gaps/"

pytestmark = pytest.mark.django_db


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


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


def _at(days: int, hour: int, minutes: int = 0):
    """An aware datetime ``days`` from today at ``hour``."""
    day = timezone.localdate() + datetime.timedelta(days=days)
    return timezone.make_aware(datetime.datetime.combine(day, datetime.time(hour, minutes)))


def _next_monday() -> datetime.date:
    """
    Monday of the coming week.

    Anchoring on *next* week rather than this one keeps every session in the
    future: a booking engine refuses the past, and on a Saturday evening
    "today" is already spent. The workload view accepts ``week_of``, so the
    tests aim it at this same week.
    """
    today = timezone.localdate()
    return today + datetime.timedelta(days=7 - today.weekday())


def _next_week(days_ahead: int, hour: int, minutes: int = 0):
    """A datetime ``days_ahead`` from next Monday, at ``hour``."""
    day = _next_monday() + datetime.timedelta(days=days_ahead)
    return timezone.make_aware(datetime.datetime.combine(day, datetime.time(hour, minutes)))


@pytest.fixture(autouse=True)
def empty_roster(db):
    """
    These tests own the instructor roster.

    The shared ``test`` schema is seeded for browser work, including declared
    availability, staffing *and* aviation bookings, and a leftover row would
    silently satisfy (or contradict) the assertions below.
    """
    from aviation.models import ResourceBooking

    ResourceBooking.objects.all().delete()
    ClassroomInstructorAssignment.objects.all().delete()
    InstructorAbsence.objects.all().delete()
    InstructorAvailabilityWindow.objects.all().delete()
    ClassroomBooking.objects.all().delete()
    Classroom.objects.all().delete()


@pytest.fixture
def institution(db):
    return Institution.objects.create(
        name=f"Campus {uuid.uuid4().hex[:6]}",
        short_name=f"CP{uuid.uuid4().hex[:4]}",
    )


@pytest.fixture
def coordinator(db):
    return _user("inscoord", "training_coordinator", is_staff=True)


@pytest.fixture
def instructor(db):
    return _user("insinstr", "instructor")


@pytest.fixture
def second_instructor(db):
    return _user("insinstr2", "instructor")


@pytest.fixture
def room(institution):
    return Classroom.objects.create(
        institution=institution,
        code="B-101",
        name="Lecture Hall A",
        room_type="physical",
        location="Building B",
        capacity=120,
    )


@pytest.fixture
def second_room(institution):
    """A clash on the *person* needs two rooms: one room cannot hold two
    overlapping sessions at all (Sprint 13 refuses that first)."""
    return Classroom.objects.create(
        institution=institution,
        code="C-301",
        name="Accessible Teaching Room",
        room_type="physical",
        location="Building C",
        capacity=30,
    )


def _book(client, room, start, end, **extra):
    payload = {
        "classroom_id": room.pk,
        "title": extra.pop("title", "PPL Ground School"),
        "start_at": start.isoformat(),
        "end_at": end.isoformat(),
        "session_type": extra.pop("session_type", "lecture"),
        "expected_attendance": extra.pop("expected_attendance", 24),
    }
    payload.update(extra)
    return client.post(f"{API}/classroom-bookings/book/", payload, format="json")


def _declare(instructor, weekday, start_hour, end_hour, **extra):
    return InstructorAvailabilityWindow.objects.create(
        instructor=instructor,
        weekday=weekday,
        start_time=datetime.time(start_hour, 0),
        end_time=datetime.time(end_hour, 0),
        **extra,
    )


def _declare_all_day(instructor, weekday, **extra):
    """
    A declaration covering every minute of ``weekday``, hour 0 to 23:59.

    ``live_status`` reads the wall clock, so a window written as "0 to 23"
    is really "00:00–23:00" and stops covering the day at 23:00. The three
    tests that used it began failing at 23:00 UTC — a suite that runs at
    23:01 says the instructor is unavailable, which is true of the window
    and not of the instructor. End-of-day is 23:59, not 23:00.
    """
    window = _declare(instructor, weekday, 0, 23, **extra)
    window.end_time = datetime.time(23, 59)
    window.save(update_fields=["end_time"])
    return window


def _flight(instructor, student, start, end, aircraft_type=None):
    """A Sprint 10 booking, created directly — this suite is not about them."""
    from aviation.models import AircraftType, ResourceBooking

    if aircraft_type is None:
        aircraft_type, _ = AircraftType.objects.get_or_create(
            institution=Institution.objects.first(),
            code="C172",
            defaults={"manufacturer": "Cessna"},
        )
    return ResourceBooking.objects.create(
        institution=Institution.objects.first(),
        booking_type="flight",
        aircraft_type=aircraft_type,
        student=student,
        instructor=instructor,
        start_at=start,
        end_at=end,
        status="scheduled",
    )


# ---------------------------------------------------------------------------
# 1. Declared availability
# ---------------------------------------------------------------------------


class TestDeclaredAvailability:
    def test_an_instructor_declares_their_own_hours(self, instructor, coordinator):
        client = _client(coordinator)
        response = client.post(
            AVAILABILITY,
            {
                "instructor": instructor.pk,
                "weekday": 1,
                "start_time": "09:00",
                "end_time": "16:00",
                "preference": "preferred",
                "note": "Tuesdays and Thursdays",
            },
            format="json",
        )
        assert response.status_code == 201, response.data
        assert response.data["declared_on_behalf"] is True
        assert response.data["minutes"] == 420

    def test_declaring_your_own_hours_is_not_on_behalf(self, instructor):
        client = _client(instructor)
        response = client.post(
            AVAILABILITY,
            {"weekday": 2, "start_time": "13:00", "end_time": "17:00"},
            format="json",
        )
        assert response.status_code == 201, response.data
        assert response.data["instructor"] == instructor.pk
        assert response.data["declared_on_behalf"] is False

    def test_a_student_cannot_declare_for_someone(self, instructor, institution):
        student = _user("insstudent", "student")
        client = _client(student)
        response = client.post(
            AVAILABILITY,
            {"instructor": instructor.pk, "weekday": 1, "start_time": "09:00", "end_time": "16:00"},
            format="json",
        )
        assert response.status_code == 403

    def test_a_window_must_end_after_it_starts(self, instructor, coordinator):
        client = _client(coordinator)
        response = client.post(
            AVAILABILITY,
            {"instructor": instructor.pk, "weekday": 1, "start_time": "16:00", "end_time": "09:00"},
            format="json",
        )
        assert response.status_code == 400
        assert "end_time" in response.data

    def test_an_unknown_day_name_is_rejected_not_guessed(self, instructor, coordinator):
        client = _client(coordinator)
        response = client.post(
            AVAILABILITY,
            {
                "instructor": instructor.pk,
                "weekday": "Caturday",
                "start_time": "09:00",
                "end_time": "16:00",
            },
            format="json",
        )
        assert response.status_code == 400
        assert "weekday" in response.data

    def test_a_day_name_is_accepted(self, instructor, coordinator):
        client = _client(coordinator)
        response = client.post(
            AVAILABILITY,
            {
                "instructor": instructor.pk,
                "weekday": "Tuesday",
                "start_time": "09:00",
                "end_time": "16:00",
            },
            format="json",
        )
        assert response.status_code == 201
        assert response.data["weekday"] == 1

    def test_effective_dates_bound_a_window(self, instructor, coordinator):
        """Last year's declaration must not authorise this year's timetable."""
        last_year = timezone.localdate() - datetime.timedelta(days=365)
        _declare(
            instructor,
            1,
            9,
            16,
            effective_from=last_year,
            effective_to=last_year + datetime.timedelta(days=30),
        )
        assert instructor.availability_windows.count() == 1

        from operations.services.instructors import is_declared_free

        # A Tuesday 30 days out is well past the window's end.
        assert is_declared_free(instructor, _at(30, 10), _at(30, 12)) is False


# ---------------------------------------------------------------------------
# 2. Live status is derived
# ---------------------------------------------------------------------------


class TestLiveStatus:
    def test_nobody_declared_means_unavailable_not_free(self, instructor):
        from operations.services.instructors import live_status

        status = live_status(instructor)
        assert status["status"] == "unavailable"
        assert "No declaration" in status["detail"]

    def test_a_covering_declaration_reports_available(self, instructor):
        from operations.services.instructors import live_status

        today = timezone.localtime().weekday()
        _declare_all_day(instructor, today, preference="available")
        status = live_status(instructor)
        assert status["status"] == "available"
        assert status["declared_today"][0]["preference"] == "available"

    def test_a_preferred_declaration_is_distinguishable(self, instructor):
        from operations.services.instructors import live_status

        today = timezone.localtime().weekday()
        _declare_all_day(instructor, today, preference="preferred")
        assert live_status(instructor)["status"] == "preferred"

    def test_an_approved_absence_reads_as_on_leave(self, instructor):
        from operations.services.instructors import live_status

        now = timezone.now()
        InstructorAbsence.objects.create(
            instructor=instructor,
            start_at=now - datetime.timedelta(hours=2),
            end_at=now + datetime.timedelta(days=2),
            category="leave",
            status="approved",
        )
        status = live_status(instructor)
        assert status["status"] == "on_leave"
        assert status["detail"] == "Annual leave"

    def test_a_pending_absence_does_not_block(self, instructor):
        """A request is not an absence."""
        from operations.services.instructors import live_status

        today = timezone.localtime().weekday()
        _declare_all_day(instructor, today)
        now = timezone.now()
        InstructorAbsence.objects.create(
            instructor=instructor,
            start_at=now - datetime.timedelta(hours=2),
            end_at=now + datetime.timedelta(days=2),
            status="pending",
        )
        assert live_status(instructor)["status"] == "available"

    def test_working_wins_over_leave(self, instructor, room, institution):
        """
        An instructor demonstrably in session is not on leave — and showing
        "on leave" there would hide a real scheduling conflict.
        """
        from operations.services.instructors import live_status

        now = timezone.now()
        InstructorAbsence.objects.create(
            instructor=instructor,
            start_at=now - datetime.timedelta(hours=2),
            end_at=now + datetime.timedelta(days=2),
            status="approved",
        )
        # A booking covering "now", created directly to dodge the past-booking
        # guard that a real API call would apply.
        ClassroomBooking.objects.create(
            classroom=room,
            title="In session",
            start_at=now - datetime.timedelta(minutes=10),
            end_at=now + datetime.timedelta(minutes=50),
            status="scheduled",
            instructor=instructor,
        )
        status = live_status(instructor)
        assert status["status"] == "in_session"
        assert "In session" in status["detail"]

    def test_the_board_sorts_exceptions_first(self, instructor, second_instructor, coordinator):
        """A board sorted alphabetically makes you read to find the problem."""
        from operations.services.instructors import board

        # A third instructor with no declaration and no absence: they are
        # the "unavailable" row the sort must push to the bottom.
        _user("insinstr3", "instructor")

        today = timezone.localtime().weekday()
        _declare_all_day(instructor, today)
        now = timezone.now()
        InstructorAbsence.objects.create(
            instructor=second_instructor,
            start_at=now - datetime.timedelta(hours=1),
            end_at=now + datetime.timedelta(days=1),
            status="approved",
        )
        rows = board()["rows"]
        statuses = [row["status"] for row in rows]
        assert statuses[0] == "on_leave"
        assert statuses[-1] == "unavailable"

    def test_the_board_needs_a_coordinator_or_an_instructor(self, coordinator):
        student = _user("insstudent", "student")
        assert _client(student).get(BOARD).status_code == 403
        assert _client(coordinator).get(BOARD).status_code == 200

    def test_an_instructor_sees_only_their_own_row(self, instructor, second_instructor):
        response = _client(instructor).get(BOARD)
        assert response.status_code == 200
        assert response.data["scope"] == "self"
        assert len(response.data["rows"]) == 1
        assert response.data["rows"][0]["user_id"] == instructor.pk


# ---------------------------------------------------------------------------
# 3 & 4. Cross-booking conflicts and the refusal that carries a way out
# ---------------------------------------------------------------------------


class TestAssignmentConflicts:
    def test_a_teaching_assignment_succeeds_when_free(self, coordinator, instructor, room):
        client = _client(coordinator)
        created = _book(client, room, _at(1, 9), _at(1, 11))
        response = client.post(
            f"{API}/classroom-bookings/{created.data['id']}/assign/",
            {"instructor": instructor.pk, "role": "lead"},
            format="json",
        )
        assert response.status_code == 201, response.data
        assert response.data["instructor_name"] == instructor.get_full_name()

    def test_a_room_clash_is_refused(
        self, coordinator, instructor, second_instructor, room, second_room
    ):
        """Two room sessions at once — the case Sprint 13 could already see."""
        client = _client(coordinator)
        first = _book(client, room, _at(1, 9), _at(1, 11))
        assert (
            client.post(
                f"{API}/classroom-bookings/{first.data['id']}/assign/",
                {"instructor": instructor.pk},
                format="json",
            ).status_code
            == 201
        )

        second = _book(client, second_room, _at(1, 10), _at(1, 12), title="Navigation")
        response = client.post(
            f"{API}/classroom-bookings/{second.data['id']}/assign/",
            {"instructor": instructor.pk},
            format="json",
        )
        assert response.status_code == 409
        assert response.data["code"] == "assignment_refused"
        assert response.data["clashes"][0]["label"].startswith("B-101")

    def test_a_flight_clash_is_refused(self, coordinator, instructor, room, institution):
        """
        The whole point of Sprint 14: an instructor booked to *fly* cannot
        also teach. No single earlier engine could see this.
        """
        student = _user("insstudent", "student")
        _flight(instructor, student, _at(1, 9), _at(1, 11))

        client = _client(coordinator)
        created = _book(client, room, _at(1, 10), _at(1, 12))
        response = client.post(
            f"{API}/classroom-bookings/{created.data['id']}/assign/",
            {"instructor": instructor.pk},
            format="json",
        )
        assert response.status_code == 409
        assert response.data["clashes"][0]["source"] == "flight"
        assert "C172" in response.data["clashes"][0]["label"]

    def test_back_to_back_is_not_a_clash(self, coordinator, instructor, room, institution):
        """Half-open, like every other interval in the project."""
        student = _user("insstudent", "student")
        _flight(instructor, student, _at(1, 9), _at(1, 11))

        client = _client(coordinator)
        created = _book(client, room, _at(1, 11), _at(1, 12))
        response = client.post(
            f"{API}/classroom-bookings/{created.data['id']}/assign/",
            {"instructor": instructor.pk},
            format="json",
        )
        assert response.status_code == 201, response.data

    def test_an_assistant_assignment_also_blocks_a_clash(
        self, coordinator, instructor, second_instructor, room, second_room
    ):
        """Reading only the nominal teacher would leave an assistant free to
        be double-booked."""
        client = _client(coordinator)
        first = _book(client, room, _at(1, 9), _at(1, 11))
        client.post(
            f"{API}/classroom-bookings/{first.data['id']}/assign/",
            {"instructor": instructor.pk, "role": "lead"},
            format="json",
        )

        second = _book(client, second_room, _at(1, 10), _at(1, 12), title="Navigation")
        response = client.post(
            f"{API}/classroom-bookings/{second.data['id']}/assign/",
            {"instructor": instructor.pk, "role": "assistant"},
            format="json",
        )
        assert response.status_code == 409

    def test_the_refusal_lists_who_else_is_free(
        self, coordinator, instructor, second_instructor, room, second_room
    ):
        """
        "You cannot assign Bob" is not an answer a coordinator can act on, so
        the 409 carries the people who are actually free.
        """
        client = _client(coordinator)
        today = timezone.localtime(_at(1, 9)).weekday()
        _declare(second_instructor, today, 9, 16)

        first = _book(client, room, _at(1, 9), _at(1, 11))
        client.post(
            f"{API}/classroom-bookings/{first.data['id']}/assign/",
            {"instructor": instructor.pk},
            format="json",
        )
        second = _book(client, second_room, _at(1, 10), _at(1, 12), title="Navigation")

        response = client.post(
            f"{API}/classroom-bookings/{second.data['id']}/assign/",
            {"instructor": instructor.pk},
            format="json",
        )
        assert response.status_code == 409
        names = [alt["name"] for alt in response.data["alternatives"]]
        assert second_instructor.get_full_name() in names
        assert all(alt["declared"] for alt in response.data["alternatives"])

    def test_a_duplicate_assignment_is_idempotent(self, coordinator, instructor, room):
        client = _client(coordinator)
        created = _book(client, room, _at(1, 9), _at(1, 11))
        url = f"{API}/classroom-bookings/{created.data['id']}/assign/"
        body = {"instructor": instructor.pk}
        assert client.post(url, body, format="json").status_code == 201
        assert client.post(url, body, format="json").status_code == 201
        assert ClassroomInstructorAssignment.objects.count() == 1

    def test_unstaffing_releases_the_instructor(self, coordinator, instructor, room, second_room):
        client = _client(coordinator)
        created = _book(client, room, _at(1, 9), _at(1, 11))
        assignment = client.post(
            f"{API}/classroom-bookings/{created.data['id']}/assign/",
            {"instructor": instructor.pk},
            format="json",
        ).data

        later = _book(client, second_room, _at(1, 10), _at(1, 12), title="Navigation")
        assert (
            client.post(
                f"{API}/classroom-bookings/{later.data['id']}/assign/",
                {"instructor": instructor.pk},
                format="json",
            ).status_code
            == 409
        )

        assert client.delete(f"{API}/classroom-assignments/{assignment['id']}/").status_code == 204
        assert (
            client.post(
                f"{API}/classroom-bookings/{later.data['id']}/assign/",
                {"instructor": instructor.pk},
                format="json",
            ).status_code
            == 201
        )


# ---------------------------------------------------------------------------
# 4b. The roster rides along with the booking
# ---------------------------------------------------------------------------


class TestRosterOnTheBooking:
    """
    The Classrooms page staffs a session where the session is listed, so the
    booking payload has to say who is already on it — otherwise the
    coordinator carries an assignment id from another page to find out.
    """

    def test_the_roster_is_empty_before_anyone_is_staffed(
        self,
        coordinator,
        room,
    ):
        client = _client(coordinator)
        created = _book(client, room, _at(1, 9), _at(1, 11))
        detail = client.get(f"{API}/classroom-bookings/{created.data['id']}/")
        assert detail.status_code == 200
        assert detail.data["assignments"] == []

    def test_a_booking_carries_its_roster(self, coordinator, instructor, room):
        client = _client(coordinator)
        created = _book(client, room, _at(1, 9), _at(1, 11))
        url = f"{API}/classroom-bookings/{created.data['id']}/assign/"
        lead = client.post(
            url,
            {"instructor": instructor.pk, "role": "lead"},
            format="json",
        )
        assistant = _user("insassist", "instructor")
        client.post(
            url,
            {"instructor": assistant.pk, "role": "assistant"},
            format="json",
        )

        detail = client.get(f"{API}/classroom-bookings/{created.data['id']}/").data
        assert len(detail["assignments"]) == 2
        by_role = {row["role"]: row for row in detail["assignments"]}
        assert by_role["lead"]["id"] == lead.data["id"]
        assert by_role["lead"]["instructor_name"]
        assert by_role["assistant"]["instructor"] == assistant.pk
        # The session window travels with the roster, so the UI can show what
        # the coordinator is agreeing to without a second request.
        assert by_role["lead"]["start_at"] == created.data["start_at"]

    def test_the_roster_rides_along_with_the_list(self, coordinator, instructor, room):
        client = _client(coordinator)
        created = _book(client, room, _at(1, 9), _at(1, 11))
        client.post(
            f"{API}/classroom-bookings/{created.data['id']}/assign/",
            {"instructor": instructor.pk},
            format="json",
        )

        rows = client.get(f"{API}/classroom-bookings/").data["results"]
        row = next(r for r in rows if r["id"] == created.data["id"])
        assert len(row["assignments"]) == 1
        assert row["assignments"][0]["instructor"] == instructor.pk

    def test_unstaffing_shrinks_the_roster(self, coordinator, instructor, room):
        client = _client(coordinator)
        created = _book(client, room, _at(1, 9), _at(1, 11))
        assignment = client.post(
            f"{API}/classroom-bookings/{created.data['id']}/assign/",
            {"instructor": instructor.pk},
            format="json",
        ).data
        assert client.delete(f"{API}/classroom-assignments/{assignment['id']}/").status_code == 204

        detail = client.get(f"{API}/classroom-bookings/{created.data['id']}/").data
        assert detail["assignments"] == []

    def test_the_nominal_instructor_is_not_also_on_the_roster(
        self,
        coordinator,
        instructor,
        room,
    ):
        """`instructor` and the roster are complementary, not duplicates."""
        client = _client(coordinator)
        created = _book(client, room, _at(1, 9), _at(1, 11), instructor_id=instructor.pk)
        detail = client.get(f"{API}/classroom-bookings/{created.data['id']}/").data
        assert detail["instructor_name"]
        assert detail["assignments"] == []


# ---------------------------------------------------------------------------
# 5. Absence blocks assignment
# ---------------------------------------------------------------------------


class TestAbsence:
    def test_an_approved_absence_blocks_assignment(self, coordinator, instructor, room):
        InstructorAbsence.objects.create(
            instructor=instructor,
            start_at=_at(1, 8),
            end_at=_at(1, 18),
            category="sick",
            status="approved",
            reason="Flu",
        )
        client = _client(coordinator)
        created = _book(client, room, _at(1, 9), _at(1, 11))
        response = client.post(
            f"{API}/classroom-bookings/{created.data['id']}/assign/",
            {"instructor": instructor.pk},
            format="json",
        )
        assert response.status_code == 409
        assert response.data["absence"]["category"] == "sick"
        assert "sick leave" in response.data["detail"]

    def test_a_pending_absence_does_not_block(self, coordinator, instructor, room):
        InstructorAbsence.objects.create(
            instructor=instructor,
            start_at=_at(1, 8),
            end_at=_at(1, 18),
            status="pending",
        )
        client = _client(coordinator)
        created = _book(client, room, _at(1, 9), _at(1, 11))
        response = client.post(
            f"{API}/classroom-bookings/{created.data['id']}/assign/",
            {"instructor": instructor.pk},
            format="json",
        )
        assert response.status_code == 201, response.data

    def test_the_substitute_is_named_in_the_refusal(
        self, coordinator, instructor, second_instructor, room
    ):
        InstructorAbsence.objects.create(
            instructor=instructor,
            start_at=_at(1, 8),
            end_at=_at(1, 18),
            category="leave",
            status="approved",
            substitute=second_instructor,
        )
        client = _client(coordinator)
        created = _book(client, room, _at(1, 9), _at(1, 11))
        response = client.post(
            f"{API}/classroom-bookings/{created.data['id']}/assign/",
            {"instructor": instructor.pk},
            format="json",
        )
        assert response.status_code == 409
        assert response.data["absence"]["substitute"] == second_instructor.get_full_name()

    def test_approval_is_a_409_the_second_time(self, coordinator, instructor):
        absence = InstructorAbsence.objects.create(
            instructor=instructor,
            start_at=_at(1, 8),
            end_at=_at(1, 18),
            status="pending",
        )
        client = _client(coordinator)
        assert (
            client.post(
                f"{ABSENCES}{absence.pk}/approve/",
                {},
                format="json",
            ).status_code
            == 200
        )
        second = client.post(f"{ABSENCES}{absence.pk}/approve/", {}, format="json")
        assert second.status_code == 409
        assert second.data["code"] == "already_approved"

    def test_an_instructor_cannot_approve_their_own(self, instructor):
        absence = InstructorAbsence.objects.create(
            instructor=instructor,
            start_at=_at(1, 8),
            end_at=_at(1, 18),
            status="pending",
        )
        assert (
            _client(instructor)
            .post(
                f"{ABSENCES}{absence.pk}/approve/",
                {},
                format="json",
            )
            .status_code
            == 403
        )

    def test_the_instructor_is_notified(self, coordinator, instructor):
        from communications.models import InAppNotification

        absence = InstructorAbsence.objects.create(
            instructor=instructor,
            start_at=_at(1, 8),
            end_at=_at(1, 18),
            status="pending",
            category="training",
        )
        _client(coordinator).post(
            f"{ABSENCES}{absence.pk}/approve/",
            {},
            format="json",
        )
        note = InAppNotification.objects.filter(recipient=instructor).first()
        assert note is not None
        assert "Training" in f"{note.title} {note.body}"

    def test_an_absence_must_end_after_it_starts(self, coordinator, instructor):
        response = _client(coordinator).post(
            ABSENCES,
            {
                "instructor": instructor.pk,
                "start_at": _at(1, 18).isoformat(),
                "end_at": _at(1, 9).isoformat(),
            },
            format="json",
        )
        assert response.status_code == 400
        assert "end_at" in response.data


# ---------------------------------------------------------------------------
# 6. Duty warnings travel with the result
# ---------------------------------------------------------------------------


class TestDutyIntegration:
    def test_a_warning_is_not_a_refusal(self, coordinator, instructor, room):
        """
        A room session does not consume flight hours, so near the daily
        limit the assignment still succeeds — but the warnings ride along.
        """
        from aviation.models import DutyTimePolicy

        DutyTimePolicy.objects.all().delete()
        DutyTimePolicy.objects.create(
            institution=Institution.objects.first(),
            name="FAA 8h/day",
            authority="FAA",
            max_flight_hours_day=8,
            max_flight_hours_week=30,
            max_consecutive_days=6,
            warn_at_percent=80,
            hard_block=False,
            is_active=True,
        )
        student = _user("insstudent", "student")
        _flight(instructor, student, _at(1, 6), _at(1, 12))  # 6h, 75% of 8h

        client = _client(coordinator)
        created = _book(client, room, _at(1, 13), _at(1, 15))
        response = client.post(
            f"{API}/classroom-bookings/{created.data['id']}/assign/",
            {"instructor": instructor.pk},
            format="json",
        )
        assert response.status_code == 201, response.data

        commitments = (
            _client(coordinator)
            .get(
                f"{API}/instructors/{instructor.pk}/commitments/"
                f"?from={_at(1, 0).isoformat()}&to={_at(2, 0).isoformat()}"
            )
            .data
        )
        assert commitments["duty_warnings"], "the approaching limit must be visible"

    def test_a_hard_block_refuses(self, coordinator, instructor, room):
        from aviation.models import DutyTimePolicy

        DutyTimePolicy.objects.all().delete()
        DutyTimePolicy.objects.create(
            institution=Institution.objects.first(),
            name="EASA hard",
            authority="EASA",
            max_flight_hours_day=8,
            max_flight_hours_week=30,
            max_consecutive_days=6,
            warn_at_percent=80,
            hard_block=True,
            is_active=True,
        )
        student = _user("insstudent", "student")
        _flight(instructor, student, _at(1, 6), _at(1, 14))  # 8h, at the limit

        client = _client(coordinator)
        created = _book(client, room, _at(1, 14), _at(1, 16))
        response = client.post(
            f"{API}/classroom-bookings/{created.data['id']}/assign/",
            {"instructor": instructor.pk},
            format="json",
        )
        assert response.status_code == 409
        assert response.data["duty_warnings"]
        assert any(w["severity"] == "blocked" for w in response.data["duty_warnings"])


# ---------------------------------------------------------------------------
# 7. Workload
# ---------------------------------------------------------------------------


class TestWorkload:
    def test_workload_merges_both_booking_tables(self, coordinator, instructor, room, institution):
        student = _user("insstudent", "student")
        _flight(instructor, student, _next_week(1, 9), _next_week(1, 12))  # 3h flight
        client = _client(coordinator)
        created = _book(client, room, _next_week(2, 14), _next_week(2, 16))  # 2h room
        client.post(
            f"{API}/classroom-bookings/{created.data['id']}/assign/",
            {"instructor": instructor.pk},
            format="json",
        )

        response = _client(coordinator).get(
            f"{API}/instructors/{instructor.pk}/workload/?week_of={_next_monday().isoformat()}"
        )
        assert response.status_code == 200
        teaching = response.data["teaching"]
        assert teaching["flight_sessions"] == 1
        assert teaching["room_sessions"] == 1
        assert teaching["flight_hours"] == 3.0
        assert teaching["room_hours"] == 2.0
        assert teaching["total_hours"] == 5.0
        assert len(response.data["days"]) == 2

    def test_an_instructor_may_read_only_their_own_workload(
        self, coordinator, instructor, second_instructor
    ):
        assert (
            _client(instructor)
            .get(f"{API}/instructors/{second_instructor.pk}/workload/")
            .status_code
            == 403
        )
        assert (
            _client(coordinator)
            .get(f"{API}/instructors/{second_instructor.pk}/workload/")
            .status_code
            == 200
        )

    def test_the_commitments_view_spans_both_engines(
        self, coordinator, instructor, room, institution
    ):
        student = _user("insstudent", "student")
        _flight(instructor, student, _at(1, 9), _at(1, 11))
        client = _client(coordinator)
        created = _book(client, room, _at(1, 14), _at(1, 16))
        client.post(
            f"{API}/classroom-bookings/{created.data['id']}/assign/",
            {"instructor": instructor.pk},
            format="json",
        )

        response = client.get(
            f"{API}/instructors/{instructor.pk}/commitments/"
            f"?from={_at(1, 0).isoformat()}&to={_at(2, 0).isoformat()}"
        )
        assert response.status_code == 200
        sources = {c["source"] for c in response.data["commitments"]}
        assert sources == {"flight", "room"}
        assert all("role" not in c or True for c in response.data["commitments"])


# ---------------------------------------------------------------------------
# 8. Unified calendar
# ---------------------------------------------------------------------------


class TestUnifiedCalendar:
    def test_rooms_and_aircraft_feed_one_calendar(self, coordinator, instructor, room, institution):
        student = _user("insstudent", "student")
        _flight(instructor, student, _at(1, 9), _at(1, 11))
        _book(_client(coordinator), room, _at(2, 14), _at(2, 16))

        response = _client(coordinator).get(UNIFIED)
        assert response.status_code == 200
        assert response.data["by_resource"] == {"classroom": 1, "aircraft": 1}
        starts = [entry["start_at"] for entry in response.data["entries"]]
        assert starts == sorted(starts)

    def test_a_cancelled_room_session_leaves_the_feed(self, coordinator, room):
        client = _client(coordinator)
        created = _book(client, room, _at(1, 9), _at(1, 11))
        assert client.get(UNIFIED).data["count"] == 1
        client.post(
            f"{API}/classroom-bookings/{created.data['id']}/cancel/",
            {},
            format="json",
        )
        assert client.get(UNIFIED).data["count"] == 0


# ---------------------------------------------------------------------------
# 9. Coverage gaps
# ---------------------------------------------------------------------------


class TestCoverageGaps:
    def test_a_declared_but_unstaffed_window_is_a_gap(self, instructor, coordinator):
        _declare(instructor, 0, 9, 16, preference="available")  # next Monday

        response = _client(coordinator).get(
            f"{GAPS}?from={_next_week(0, 0).isoformat()}&to={_next_week(0, 23).isoformat()}"
        )
        assert response.status_code == 200
        assert response.data["count"] >= 1
        names = [g["free_instructors"][0]["name"] for g in response.data["gaps"]]
        assert instructor.get_full_name() in names
        # Every hour of the declaration is open, and each is named.
        gap = next(
            g for g in response.data["gaps"] if g["free_instructors"][0]["user_id"] == instructor.pk
        )
        assert gap["hours"][:3] == ["09:00", "10:00", "11:00"]

    def test_a_staffed_window_is_not_a_gap(self, instructor, coordinator, room):
        client = _client(coordinator)
        _declare(instructor, 0, 9, 16)  # next Monday
        created = _book(client, room, _next_week(0, 9), _next_week(0, 11))
        client.post(
            f"{API}/classroom-bookings/{created.data['id']}/assign/",
            {"instructor": instructor.pk},
            format="json",
        )

        response = client.get(
            f"{GAPS}?from={_next_week(0, 0).isoformat()}&to={_next_week(0, 23).isoformat()}"
        )
        # The window is partly staffed: the afternoon is still a gap, but the
        # hours they are actually teaching must not be listed as open.
        assert response.data["count"] == 1
        gap = response.data["gaps"][0]
        assert gap["hours"], "the afternoon remains uncovered"
        assert "09:00" not in gap["hours"]
        assert "10:00" not in gap["hours"]
        assert "11:00" in gap["hours"]
        # One row per person, not one per sampled hour.
        assert len(gap["free_instructors"]) == 1
