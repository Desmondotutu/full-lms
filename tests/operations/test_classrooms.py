"""
Sprint 13 — classroom & session management (Phase 3, §3.5).

What is covered:

1. **The registry** — physical, virtual and hybrid rooms; a code is unique per
   institution; a physical room needs seats; a virtual room fits anyone.
2. **Conflicts are refused, never silently overwritten** — a double booking is
   a **409** that carries the overlapping session *and* real alternatives,
   because a coordinator cannot act on "no" alone (the Sprint 10 contract).
3. **Half-open intervals** — 10:00–11:00 and 11:00–12:00 do *not* clash, while
   a 10:30 start does. The boundary case is where booking engines are wrong.
4. **The availability grid** — every hour of a day is free or in use, with
   utilisation derived rather than stored.
5. **Capacity is enforced on write** — a 12-seat room cannot take 30 students.
6. **Cancellation releases the slot** — and is idempotence-safe.
7. **The calendar feed** spans today, next week and next month.
8. **Authority** — a student may read the estate and book nothing; only
   schedule.manage holders write.

Like the other suites in this project, this file deletes its own rows so a
shared schema cannot leak state between files.
"""

import datetime
import uuid

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from academic.models.institution import Institution
from accounts.models.custom_user import CustomUser
from operations.classroom_models import Classroom, ClassroomBooking

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "AviationTest123!"

API = "/api/operations"
CLASSROOMS = f"{API}/classrooms/"
BOOKINGS = f"{API}/classroom-bookings/"
CONFLICTS = f"{API}/classroom-conflicts/"
CALENDAR = f"{API}/room-calendar/"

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


def _tomorrow(hour: int, minutes: int = 0):
    """A naive-safe aware datetime ``hour`` hours into tomorrow."""
    day = timezone.localdate() + datetime.timedelta(days=1)
    return timezone.make_aware(datetime.datetime.combine(day, datetime.time(hour, minutes)))


def _future(days: int, hour: int = 9):
    """``days`` from today at ``hour`` — for out-of-window calendar checks."""
    day = timezone.localdate() + datetime.timedelta(days=days)
    return timezone.make_aware(datetime.datetime.combine(day, datetime.time(hour)))


@pytest.fixture(autouse=True)
def empty_estate(db):
    """
    These tests own the classroom estate.

    The shared ``test`` schema is seeded for browser work — five rooms and
    fourteen sessions — and a leftover booking would answer assertions meant
    for this test (a "clash" that is really somebody else's timetable). The
    delete runs *before* the test, inside its transaction, for the same
    reason the aviation suites do it: a teardown delete would be rolled back
    with the rest of the test and so would never reach the next one.
    """
    ClassroomBooking.objects.all().delete()
    Classroom.objects.all().delete()


@pytest.fixture
def coordinator(db):
    # training_coordinator holds SCHEDULE_MANAGE — the person who books rooms.
    return _user("opscoord", "training_coordinator", is_staff=True)


@pytest.fixture
def student(db):
    return _user("opsstudent", "student")


@pytest.fixture
def instructor(db):
    return _user("opsinstr", "instructor")


@pytest.fixture
def institution(db):
    """Its own institution: a shared schema cannot be trusted to have one."""
    return Institution.objects.create(
        name=f"Campus {uuid.uuid4().hex[:6]}",
        short_name=f"CP{uuid.uuid4().hex[:4]}",
    )


@pytest.fixture
def lecture_room(institution):
    return Classroom.objects.create(
        institution=institution,
        code="B-101",
        name="Lecture Hall A",
        room_type="physical",
        location="Building B, floor 1",
        capacity=120,
        equipment=["projector", "whiteboard"],
        accessibility_features=["wheelchair_ramp"],
    )


@pytest.fixture
def small_room(institution):
    return Classroom.objects.create(
        institution=institution,
        code="B-204",
        name="Seminar Room",
        room_type="physical",
        location="Building B, floor 2",
        capacity=12,
    )


@pytest.fixture
def virtual_room(institution):
    return Classroom.objects.create(
        institution=institution,
        code="V-01",
        name="Zoom Studio",
        room_type="virtual",
        capacity=0,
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
    return client.post(f"{BOOKINGS}book/", payload, format="json")


# ---------------------------------------------------------------------------
# 1. The registry
# ---------------------------------------------------------------------------


class TestRegistry:
    def test_coordinator_creates_a_room(self, coordinator, institution):
        client = _client(coordinator)
        response = client.post(
            CLASSROOMS,
            {
                "institution": institution.pk,
                "code": "C-301",
                "name": "Design Studio",
                "room_type": "physical",
                "location": "Building C",
                "capacity": 30,
                "equipment": ["whiteboard"],
            },
            format="json",
        )
        assert response.status_code == 201, response.data
        assert response.data["code"] == "C-301"
        assert Classroom.objects.filter(code="C-301").exists()

    def test_duplicate_code_in_one_institution_is_rejected(self, coordinator, lecture_room):
        client = _client(coordinator)
        response = client.post(
            CLASSROOMS,
            {
                "institution": lecture_room.institution_id,
                "code": "B-101",
                "name": "Clash",
                "room_type": "physical",
                "capacity": 10,
            },
            format="json",
        )
        assert response.status_code == 400
        # DRF surfaces the UniqueConstraint as a non-field error.
        assert "non_field_errors" in response.data or "code" in response.data

    def test_physical_room_without_capacity_is_rejected(self, coordinator, institution):
        client = _client(coordinator)
        response = client.post(
            CLASSROOMS,
            {
                "institution": institution.pk,
                "code": "P-1",
                "name": "Nowhere",
                "room_type": "physical",
                "capacity": 0,
            },
            format="json",
        )
        assert response.status_code == 400
        assert "capacity" in response.data

    def test_virtual_room_needs_no_capacity(self, coordinator, institution):
        client = _client(coordinator)
        response = client.post(
            CLASSROOMS,
            {
                "institution": institution.pk,
                "code": "V-99",
                "name": "Teams Room",
                "room_type": "virtual",
                "capacity": 0,
            },
            format="json",
        )
        assert response.status_code == 201, response.data

    def test_listing_is_paginated_and_filterable(self, coordinator, lecture_room, small_room):
        client = _client(coordinator)
        response = client.get(CLASSROOMS)
        assert response.status_code == 200
        results = response.data["results"]
        assert {r["code"] for r in results} >= {"B-101", "B-204"}

        physical = client.get(f"{CLASSROOMS}?room_type=physical").data["results"]
        assert all(r["room_type"] == "physical" for r in physical)

        searched = client.get(f"{CLASSROOMS}?search=Seminar").data["results"]
        assert [r["code"] for r in searched] == ["B-204"]

    def test_a_room_with_scheduled_bookings_cannot_be_deleted(self, coordinator, lecture_room):
        client = _client(coordinator)
        assert _book(client, lecture_room, _tomorrow(9), _tomorrow(11)).status_code == 201
        response = client.delete(f"{CLASSROOMS}{lecture_room.pk}/")
        assert response.status_code == 400
        assert "bookings" in str(response.data).lower()


# ---------------------------------------------------------------------------
# 2 & 3. Conflict refusal with alternatives, and the half-open interval
# ---------------------------------------------------------------------------


class TestConflicts:
    def test_a_double_booking_is_refused_with_the_clash(self, coordinator, lecture_room):
        client = _client(coordinator)
        assert (
            _book(
                client,
                lecture_room,
                _tomorrow(9),
                _tomorrow(11),
                title="Instrumentation",
                expected_attendance=40,
            ).status_code
            == 201
        )

        response = _book(
            client,
            lecture_room,
            _tomorrow(10),
            _tomorrow(12),
            title="Navigation",
            expected_attendance=40,
        )
        assert response.status_code == 409
        assert response.data["code"] == "conflict"
        assert "Instrumentation" in response.data["detail"]
        assert response.data["overlapping"]["title"] == "Instrumentation"
        assert response.data["overlapping"]["instructor"] == ""

    def test_the_refusal_carries_rooms_that_are_actually_free(
        self, coordinator, lecture_room, small_room
    ):
        client = _client(coordinator)
        _book(client, lecture_room, _tomorrow(9), _tomorrow(11), expected_attendance=40)

        response = _book(
            client,
            lecture_room,
            _tomorrow(9),
            _tomorrow(11),
            title="Navigation",
            expected_attendance=10,
        )
        assert response.status_code == 409
        rooms = {a["code"] for a in response.data["alternatives"] if a["kind"] == "room"}
        # The taken room may come back as a *slot*, but never as a free room
        # for this very window.
        assert rooms == {"B-204"}

    def test_alternatives_respect_capacity(self, coordinator, lecture_room, small_room):
        """A 12-seat room is not an alternative for 40 students."""
        client = _client(coordinator)
        _book(client, lecture_room, _tomorrow(9), _tomorrow(11), expected_attendance=40)
        response = _book(
            client,
            lecture_room,
            _tomorrow(9),
            _tomorrow(11),
            expected_attendance=40,
        )
        assert all(a["capacity"] >= 40 for a in response.data["alternatives"])

    def test_the_same_room_offers_free_slots_when_no_room_is_free(self, coordinator, lecture_room):
        """With one room in the estate the way out must be a *time*, not a room."""
        client = _client(coordinator)
        _book(client, lecture_room, _tomorrow(9), _tomorrow(20), expected_attendance=10)
        response = _book(
            client,
            lecture_room,
            _tomorrow(9),
            _tomorrow(10),
            expected_attendance=10,
        )
        assert response.status_code == 409
        assert response.data["alternatives"]
        assert all(a["kind"] == "slot" for a in response.data["alternatives"])
        assert all(a["code"] == "B-101" for a in response.data["alternatives"])

    def test_back_to_back_bookings_do_not_clash(self, coordinator, lecture_room):
        """Half-open intervals: 10:00–11:00 and 11:00–12:00 are fine."""
        client = _client(coordinator)
        assert _book(client, lecture_room, _tomorrow(10), _tomorrow(11)).status_code == 201
        assert (
            _book(
                client,
                lecture_room,
                _tomorrow(11),
                _tomorrow(12),
                title="Back to back",
            ).status_code
            == 201
        )

    def test_a_thirty_minute_overlap_does_clash(self, coordinator, lecture_room):
        client = _client(coordinator)
        _book(client, lecture_room, _tomorrow(10), _tomorrow(12))
        response = _book(client, lecture_room, _tomorrow(11, 30), _tomorrow(13))
        assert response.status_code == 409

    def test_cancelling_releases_the_slot_for_a_neighbour(self, coordinator, lecture_room):
        client = _client(coordinator)
        first = _book(client, lecture_room, _tomorrow(9), _tomorrow(11), title="Navigation")
        booking_id = first.data["id"]

        assert _book(client, lecture_room, _tomorrow(10), _tomorrow(12)).status_code == 409
        assert (
            client.post(
                f"{BOOKINGS}{booking_id}/cancel/",
                {"reason": "Room closed"},
                format="json",
            ).status_code
            == 200
        )
        assert _book(client, lecture_room, _tomorrow(10), _tomorrow(12)).status_code == 201

    def test_a_cancelled_booking_cannot_be_cancelled_twice(self, coordinator, lecture_room):
        client = _client(coordinator)
        created = _book(client, lecture_room, _tomorrow(9), _tomorrow(10))
        assert (
            client.post(
                f"{BOOKINGS}{created.data['id']}/cancel/",
                {},
                format="json",
            ).status_code
            == 200
        )
        second = client.post(
            f"{BOOKINGS}{created.data['id']}/cancel/",
            {},
            format="json",
        )
        assert second.status_code == 409
        assert second.data["code"] == "already_cancelled"

    def test_a_virtual_room_is_never_a_conflict_for_headcount(
        self, coordinator, lecture_room, virtual_room
    ):
        client = _client(coordinator)
        assert (
            _book(
                client,
                virtual_room,
                _tomorrow(9),
                _tomorrow(11),
                expected_attendance=900,
                title="Cohort lecture",
            ).status_code
            == 201
        )
        assert (
            _book(
                client, lecture_room, _tomorrow(9), _tomorrow(11), expected_attendance=50
            ).status_code
            == 201
        )


# ---------------------------------------------------------------------------
# Structural refusals (400, not 409)
# ---------------------------------------------------------------------------


class TestStructuralRefusals:
    def test_a_room_too_small_is_a_400(self, coordinator, small_room):
        client = _client(coordinator)
        response = _book(
            client,
            small_room,
            _tomorrow(9),
            _tomorrow(11),
            expected_attendance=30,
        )
        assert response.status_code == 400
        assert "12" in str(response.data)

    def test_a_booking_in_the_past_is_a_400(self, coordinator, lecture_room):
        client = _client(coordinator)
        yesterday = timezone.now() - datetime.timedelta(days=1)
        response = _book(
            client,
            lecture_room,
            yesterday,
            yesterday + datetime.timedelta(hours=2),
        )
        assert response.status_code == 400
        assert "past" in str(response.data).lower()

    def test_end_before_start_is_a_400(self, coordinator, lecture_room):
        client = _client(coordinator)
        response = _book(client, lecture_room, _tomorrow(12), _tomorrow(10))
        assert response.status_code == 400

    def test_a_booking_over_twelve_hours_is_a_400(self, coordinator, lecture_room):
        client = _client(coordinator)
        response = _book(client, lecture_room, _tomorrow(8), _tomorrow(23))
        assert response.status_code == 400
        assert "12 hours" in str(response.data)


# ---------------------------------------------------------------------------
# 4. The availability grid
# ---------------------------------------------------------------------------


class TestAvailability:
    def test_the_grid_marks_every_hour_free_or_in_use(self, coordinator, lecture_room):
        client = _client(coordinator)
        _book(client, lecture_room, _tomorrow(9), _tomorrow(11))

        response = client.get(
            f"{CLASSROOMS}{lecture_room.pk}/availability/?date={_tomorrow(0).date()}"
        )
        assert response.status_code == 200
        assert response.data["classroom"]["code"] == "B-101"
        slots = {slot["hour"]: slot for slot in response.data["slots"]}
        assert slots[9]["state"] == "in_use"
        assert slots[9]["booking"]["title"] == "PPL Ground School"
        assert slots[8]["state"] == "free"
        assert slots[15]["state"] == "free"
        assert len(response.data["slots"]) == 14  # 07:00–21:00

    def test_utilisation_is_derived_from_the_bookings(self, coordinator, lecture_room):
        client = _client(coordinator)
        _book(client, lecture_room, _tomorrow(9), _tomorrow(11))  # 2h of 14h
        data = client.get(
            f"{CLASSROOMS}{lecture_room.pk}/availability/?date={_tomorrow(0).date()}"
        ).data
        assert data["booked_hours"] == 2.0
        assert data["utilisation_percent"] == 14

    def test_the_flat_alias_matches_the_viewset(self, coordinator, lecture_room):
        client = _client(coordinator)
        _book(client, lecture_room, _tomorrow(9), _tomorrow(11))
        response = client.get(
            f"{API}/rooms/{lecture_room.pk}/availability/?date={_tomorrow(0).date()}"
        )
        assert response.status_code == 200
        assert response.data["booked_hours"] == 2.0

    def test_an_empty_day_is_all_free(self, coordinator, lecture_room):
        client = _client(coordinator)
        data = client.get(f"{CLASSROOMS}{lecture_room.pk}/availability/?date=2030-01-15").data
        assert data["bookings"] == []
        assert all(slot["state"] == "free" for slot in data["slots"])
        assert data["utilisation_percent"] == 0


# ---------------------------------------------------------------------------
# 5. Day conflicts (the audit aid)
# ---------------------------------------------------------------------------


class TestDayConflicts:
    def test_a_clean_day_reports_nothing(self, coordinator, lecture_room, small_room):
        client = _client(coordinator)
        _book(client, lecture_room, _tomorrow(9), _tomorrow(11))
        _book(client, small_room, _tomorrow(9), _tomorrow(11))
        response = client.get(f"{CONFLICTS}?date={_tomorrow(0).date()}")
        assert response.status_code == 200
        assert response.data["count"] == 0

    def test_an_overlap_written_around_the_guard_is_reported(
        self, coordinator, lecture_room, small_room
    ):
        """
        ``create_booking`` refuses the clash, but an import or a direct write
        can still produce one. The audit aid must surface it.
        """
        ClassroomBooking.objects.create(
            classroom=lecture_room,
            title="Direct A",
            start_at=_tomorrow(9),
            end_at=_tomorrow(12),
        )
        ClassroomBooking.objects.create(
            classroom=lecture_room,
            title="Direct B",
            start_at=_tomorrow(11),
            end_at=_tomorrow(13),
        )
        client = _client(coordinator)
        response = client.get(f"{CONFLICTS}?date={_tomorrow(0).date()}")
        assert response.data["count"] == 1
        conflict = response.data["conflicts"][0]
        assert conflict["code"] == "B-101"
        assert conflict["earlier"]["title"] == "Direct A"
        assert conflict["later"]["title"] == "Direct B"

    def test_a_cancelled_overlap_does_not_count(self, coordinator, lecture_room):
        first = ClassroomBooking.objects.create(
            classroom=lecture_room,
            title="Direct A",
            start_at=_tomorrow(9),
            end_at=_tomorrow(12),
        )
        ClassroomBooking.objects.create(
            classroom=lecture_room,
            title="Direct B",
            start_at=_tomorrow(11),
            end_at=_tomorrow(13),
        )
        first.cancel(None, "withdrawn")
        client = _client(coordinator)
        response = client.get(f"{CONFLICTS}?date={_tomorrow(0).date()}")
        assert response.data["count"] == 0


# ---------------------------------------------------------------------------
# 6. The calendar feed
# ---------------------------------------------------------------------------


class TestRoomCalendar:
    def test_the_feed_spans_the_coming_month(self, coordinator, lecture_room):
        client = _client(coordinator)
        _book(client, lecture_room, _tomorrow(9), _tomorrow(11))

        response = client.get(CALENDAR)
        assert response.status_code == 200
        assert response.data["days"] == 30
        entries = response.data["entries"]
        assert len(entries) == 1
        assert entries[0]["resource"] == "classroom"
        assert entries[0]["label"].startswith("B-101 · ")
        assert entries[0]["location"] == lecture_room.location

    def test_the_feed_is_sorted_so_the_grid_reads_top_down(
        self, coordinator, lecture_room, small_room
    ):
        client = _client(coordinator)
        _book(client, lecture_room, _tomorrow(16), _tomorrow(17))
        _book(client, small_room, _tomorrow(9), _tomorrow(10), expected_attendance=8)

        entries = client.get(CALENDAR).data["entries"]
        assert [e["label"].split(" · ")[0] for e in entries] == ["B-204", "B-101"]
        assert entries == sorted(entries, key=lambda e: e["start_at"])

    def test_the_instructor_travels_with_the_entry(self, coordinator, instructor, lecture_room):
        client = _client(coordinator)
        _book(client, lecture_room, _tomorrow(9), _tomorrow(11), instructor_id=instructor.pk)
        entry = client.get(CALENDAR).data["entries"][0]
        assert entry["instructor"] == instructor.get_full_name()

    def test_a_cancelled_session_leaves_the_feed(self, coordinator, lecture_room):
        client = _client(coordinator)
        created = _book(client, lecture_room, _tomorrow(9), _tomorrow(11))
        client.post(f"{BOOKINGS}{created.data['id']}/cancel/", {}, format="json")
        assert client.get(CALENDAR).data["count"] == 0

    def test_a_narrow_window_excludes_a_distant_session(self, coordinator, lecture_room):
        client = _client(coordinator)
        far = _future(40)
        _book(client, lecture_room, far, far + datetime.timedelta(hours=2))
        assert client.get(CALENDAR).data["count"] == 0
        assert client.get(f"{CALENDAR}?days=60").data["count"] == 1


# ---------------------------------------------------------------------------
# 7. Authority
# ---------------------------------------------------------------------------


class TestAuthority:
    def test_a_student_may_read_the_estate(self, student, lecture_room):
        client = _client(student)
        response = client.get(CLASSROOMS)
        assert response.status_code == 200
        assert any(r["code"] == "B-101" for r in response.data["results"])

    def test_a_student_may_not_book_a_room(self, student, lecture_room):
        client = _client(student)
        response = _book(client, lecture_room, _tomorrow(9), _tomorrow(11))
        assert response.status_code == 403
        assert ClassroomBooking.objects.count() == 0

    def test_a_student_may_not_create_a_room(self, student, institution):
        client = _client(student)
        response = client.post(
            CLASSROOMS,
            {
                "institution": institution.pk,
                "code": "X-1",
                "name": "Mine",
                "room_type": "physical",
                "capacity": 10,
            },
            format="json",
        )
        assert response.status_code == 403

    def test_an_anonymous_caller_is_refused(self, lecture_room):
        client = APIClient(SERVER_NAME=TEST_DOMAIN)
        assert client.get(CLASSROOMS).status_code in (401, 403)


# ---------------------------------------------------------------------------
# 8. Booking writes
# ---------------------------------------------------------------------------


class TestBookingWrites:
    def test_a_booking_records_the_instructor_and_notifies(
        self, coordinator, instructor, lecture_room
    ):
        from communications.models import InAppNotification

        client = _client(coordinator)
        response = _book(
            client,
            lecture_room,
            _tomorrow(9),
            _tomorrow(11),
            instructor_id=instructor.pk,
            title="Hazard Perception",
        )
        assert response.status_code == 201, response.data
        assert response.data["instructor_name"] == instructor.get_full_name()
        assert response.data["duration_minutes"] == 120
        assert response.data["is_active"] is True

        note = InAppNotification.objects.filter(recipient=instructor).first()
        assert note is not None
        assert "Hazard Perception" in f"{note.title} {note.body}"
        assert "B-101" in f"{note.title} {note.body}"

    def test_completion_closes_the_session_out(self, coordinator, lecture_room):
        client = _client(coordinator)
        created = _book(client, lecture_room, _tomorrow(9), _tomorrow(11))
        response = client.post(f"{BOOKINGS}{created.data['id']}/complete/", {}, format="json")
        assert response.status_code == 200
        assert response.data["status"] == "completed"
        assert response.data["is_active"] is False

    def test_a_completed_booking_cannot_be_completed_again(self, coordinator, lecture_room):
        client = _client(coordinator)
        created = _book(client, lecture_room, _tomorrow(9), _tomorrow(11))
        client.post(f"{BOOKINGS}{created.data['id']}/complete/", {}, format="json")
        again = client.post(f"{BOOKINGS}{created.data['id']}/complete/", {}, format="json")
        assert again.status_code == 409
        assert again.data["code"] == "not_scheduled"

    def test_a_completed_session_releases_the_slot(self, coordinator, lecture_room):
        """
        Only ``scheduled`` holds a room. A session marked complete is history,
        so it must not keep blocking a future booking in the same window.
        """
        client = _client(coordinator)
        created = _book(client, lecture_room, _tomorrow(9), _tomorrow(11))
        client.post(f"{BOOKINGS}{created.data['id']}/complete/", {}, format="json")
        assert (
            _book(
                client,
                lecture_room,
                _tomorrow(10),
                _tomorrow(11),
                title="Second sitting",
            ).status_code
            == 201
        )

    def test_the_booking_list_filters_by_room_and_status(
        self, coordinator, lecture_room, small_room
    ):
        client = _client(coordinator)
        one = _book(client, lecture_room, _tomorrow(9), _tomorrow(11))
        _book(client, small_room, _tomorrow(14), _tomorrow(16), expected_attendance=8)
        client.post(f"{BOOKINGS}{one.data['id']}/cancel/", {}, format="json")

        scheduled = client.get(f"{BOOKINGS}?status=scheduled").data["results"]
        assert len(scheduled) == 1
        assert scheduled[0]["classroom_code"] == "B-204"

        by_room = client.get(f"{BOOKINGS}?classroom={lecture_room.pk}").data["results"]
        assert [b["status"] for b in by_room] == ["cancelled"]

        upcoming = client.get(f"{BOOKINGS}?upcoming=1").data["results"]
        assert len(upcoming) == 1


# ---------------------------------------------------------------------------
# 9. Model invariants
# ---------------------------------------------------------------------------


class TestModelInvariants:
    def test_duration_and_overlaps(self, lecture_room):
        def _window(start_hour, end_hour, minutes=0):
            return ClassroomBooking(
                classroom=lecture_room,
                title="x",
                start_at=_tomorrow(start_hour, minutes),
                end_at=_tomorrow(end_hour),
            )

        long_booking = ClassroomBooking(
            classroom=lecture_room,
            title="x",
            start_at=_tomorrow(9),
            end_at=_tomorrow(11, 30),
        )
        assert long_booking.duration_minutes == 150

        # Half-open: touching at 11:00 does not overlap.
        assert not long_booking.overlaps(
            ClassroomBooking(
                classroom=lecture_room, title="y", start_at=_tomorrow(11, 30), end_at=_tomorrow(12)
            )
        )
        # A 15-minute intrusion does.
        assert long_booking.overlaps(
            ClassroomBooking(
                classroom=lecture_room, title="z", start_at=_tomorrow(11, 15), end_at=_tomorrow(12)
            )
        )

    def test_fits_is_capacity_aware(self, lecture_room, virtual_room):
        assert lecture_room.fits(100) is True
        assert lecture_room.fits(200) is False
        assert virtual_room.fits(10_000) is True
        assert virtual_room.is_virtual is True

    def test_cancelling_stamps_the_auditor(self, lecture_room, coordinator):
        booking = ClassroomBooking.objects.create(
            classroom=lecture_room,
            title="x",
            start_at=_tomorrow(9),
            end_at=_tomorrow(10),
        )
        booking.cancel(coordinator, "instructor off sick")
        booking.refresh_from_db()
        assert booking.status == "cancelled"
        assert booking.cancelled_by_id == coordinator.pk
        assert booking.cancelled_at is not None
        assert booking.cancellation_reason == "instructor off sick"
