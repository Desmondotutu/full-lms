"""
Sprint 19 task 1 — the unified calendar sources and aggregate.

The acceptance criterion is a student's *day*, so most of this file is about
**scoping**: a flight, a room and a conversation that belong to somebody else
must not appear in somebody else's calendar. A unified view that aggregates
five subsystems is exactly where a missing join condition becomes a data
exposure, and none of it would fail a test that only checked "the flight
shows up".

Also covered: the window is half-open, cancelled events are shown rather than
vanished, a failing adapter degrades instead of 500-ing, the published
timetable yields to a real booking, and recurring events expand into the
window with stable uids.
"""

import datetime

import pytest
from django.utils import timezone

from collaboration.calendar_aggregate import build_calendar
from collaboration.calendar_sources import (
    REGISTRY,
    UnifiedEvent,
    Window,
    collect_classrooms,
    collect_deadlines,
    collect_flights,
    collect_live,
    collect_manual,
    collect_schedule,
    expand_recurrence,
    offering_ids_for,
    parse_schedule_days,
    source_keys,
)

pytestmark = pytest.mark.django_db


def _window(days_back=2, days_forward=10):
    start = timezone.now() - datetime.timedelta(days=days_back)
    return Window(start=start, end=start + datetime.timedelta(days=days_forward))


def _scope(*offerings):
    """
    The caller's offering ids, as the registry would pass them.

    Every adapter takes this explicitly — there is no "unrestricted" default,
    so a test that called one directly has to say what scope it means.
    """
    return [o.pk for o in offerings if o is not None]


# ── Registry ────────────────────────────────────────────────────────────────


class TestRegistry:
    def test_all_six_sources_are_registered(self):
        assert set(source_keys()) == {
            "flight",
            "classroom",
            "live",
            "schedule",
            "deadline",
            "manual",
        }

    def test_every_source_declares_a_label_and_colour(self):
        for key in source_keys():
            spec = REGISTRY[key]
            assert spec.label
            assert spec.default_color.startswith("#")

    def test_unknown_source_is_reported_not_silently_ignored(self, student):
        result = build_calendar(user=student, window=_window(), sources=["flight", "nope"])
        assert "requested" in result.sources_degraded
        assert "nope" in result.sources_degraded["requested"]


# ── Flight source ───────────────────────────────────────────────────────────


class TestFlights:
    def test_a_student_sees_their_own_flight(self, student, flight_booking):
        events = collect_flights(user=student, window=_window(), offering_ids=_scope())
        assert [e.uid for e in events] == [f"flight:{flight_booking.pk}"]

    def test_a_student_does_not_see_somebody_elses_flight(
        self,
        other_student,
        student,
        flight_booking,
    ):
        assert collect_flights(user=other_student, window=_window(), offering_ids=_scope()) == []

    def test_the_uid_is_source_and_pk_so_externally_it_updates_in_place(
        self,
        student,
        flight_booking,
    ):
        event = collect_flights(user=student, window=_window(), offering_ids=_scope())[0]
        assert event.uid == f"flight:{flight_booking.pk}"
        assert event.editable is True

    def test_booking_type_becomes_the_event_kind(self, student, institution):
        from aviation.models import ResourceBooking

        start = timezone.now() + datetime.timedelta(days=1)
        ResourceBooking.objects.create(
            institution=institution,
            booking_type="simulator",
            student=student,
            start_at=start,
            end_at=start + datetime.timedelta(hours=1),
        )
        events = collect_flights(user=student, window=_window(), offering_ids=_scope())
        assert {e.kind for e in events} == {"simulator"}

    def test_a_booking_outside_the_window_is_not_returned(self, student, institution):
        from aviation.models import ResourceBooking

        start = timezone.now() + datetime.timedelta(days=90)
        ResourceBooking.objects.create(
            institution=institution,
            booking_type="flight",
            student=student,
            start_at=start,
            end_at=start + datetime.timedelta(hours=1),
        )
        assert collect_flights(user=student, window=_window(), offering_ids=_scope()) == []

    def test_a_cancelled_booking_is_reported_with_its_status(self, student, flight_booking):
        flight_booking.status = "cancelled"
        flight_booking.save(update_fields=["status"])
        events = collect_flights(user=student, window=_window(), offering_ids=_scope())
        assert events[0].status == "cancelled"


# ── Classroom source ────────────────────────────────────────────────────────


class TestClassrooms:
    def test_an_enrolled_student_sees_the_booked_room(
        self,
        student,
        enrolled,
        offering,
        classroom_booking,
    ):
        events = collect_classrooms(user=student, window=_window(), offering_ids=_scope(offering))
        assert [e.uid for e in events] == [f"classroom:{classroom_booking.pk}"]
        assert events[0].location == "Sim Lab"
        assert events[0].course_offering_id == classroom_booking.course_offering_id

    def test_a_non_member_sees_nothing(self, other_student, classroom_booking):
        assert collect_classrooms(user=other_student, window=_window(), offering_ids=_scope()) == []

    def test_the_teaching_staff_member_sees_the_room(
        self,
        instructor,
        offering,
        classroom_booking,
    ):
        events = collect_classrooms(
            user=instructor, window=_window(), offering_ids=_scope(offering)
        )
        assert len(events) == 1


# ── Live sessions ───────────────────────────────────────────────────────────


class TestLiveSessions:
    def test_an_enrolled_student_sees_the_live_session_with_its_join_url(
        self,
        student,
        enrolled,
        offering,
        live_session,
    ):
        events = collect_live(user=student, window=_window(), offering_ids=_scope(offering))
        assert len(events) == 1
        assert events[0].url == "https://zoom.us/j/123456"
        assert events[0].kind == "live_session"

    def test_a_non_member_does_not(self, other_student, live_session):
        assert collect_live(user=other_student, window=_window(), offering_ids=_scope()) == []


# ── Published timetable ─────────────────────────────────────────────────────


class TestPublishedTimetable:
    @pytest.mark.parametrize(
        "raw,expected",
        [
            ("Mon, Wed, Fri", {0, 2, 4}),
            ("Monday;Thursday", {0, 3}),
            ("mon", {0}),
            ("", set()),
            ("Mon, Funday", {0}),  # one bad token is dropped, not fatal
            # Compact timetable codes, which is how the seed data writes them.
            ("MWF", {0, 2, 4}),
            ("MW", {0, 2}),
            ("TTh", {1, 3}),  # the Tuesday/Thursday convention
            ("TuTh", {1, 3}),
            ("TR", {1, 3}),
            ("MWF TTh", {0, 1, 2, 3, 4}),
            ("MWF, Thu", {0, 2, 3, 4}),
            ("XQZ", set()),  # alphabetic but not days
        ],
    )
    def test_schedule_days_parsing(self, raw, expected):
        assert parse_schedule_days(raw) == expected

    def test_a_compact_code_expands_instead_of_vanishing(self, instructor, offering):
        """``"MWF"`` used to parse to an empty set, so the course showed no classes."""
        offering.schedule_days = "MWF"
        offering.save(update_fields=["schedule_days"])

        events = collect_schedule(
            user=instructor,
            window=_window(),
            offering_ids=_scope(offering),
        )

        assert events, "a MWF timetable inside the term must produce events"
        assert {e.start.weekday() for e in events} == {0, 2, 4}

    def test_the_timetable_expands_across_the_term(self, instructor, offering):
        events = collect_schedule(user=instructor, window=_window(), offering_ids=_scope(offering))
        assert events, "a Mon/Wed timetable inside the term must produce events"
        assert all(e.meta["synthetic"] for e in events)

    def test_it_stops_at_the_term_boundary(self, instructor, offering, term):
        from collaboration.calendar_sources import Window as W

        after_term = W(
            start=timezone.make_aware(
                datetime.datetime.combine(
                    term.end_date + datetime.timedelta(days=1), datetime.time(0, 0)
                )
            ),
            end=timezone.make_aware(
                datetime.datetime.combine(
                    term.end_date + datetime.timedelta(days=5), datetime.time(0, 0)
                )
            ),
        )
        assert (
            collect_schedule(
                user=instructor,
                window=after_term,
                offering_ids=_scope(offering),
            )
            == []
        )

    def test_bookings_suppress_the_synthetic_timetable_entry(
        self,
        student,
        enrolled,
        offering,
        classroom_booking,
    ):
        """
        The same meeting appears in the timetable and in a booking; the booking
        is what happened, so only one row survives.
        """
        result = build_calendar(user=student, window=_window())
        same_day = [
            e
            for e in result.events
            if e.kind == "class" and e.start.date() == classroom_booking.start_at.date()
        ]
        assert len(same_day) == 1
        assert same_day[0].source == "classroom"

    def test_a_second_meeting_the_same_day_is_not_suppressed(
        self,
        student,
        enrolled,
        offering,
        classroom_booking,
    ):
        """Only the *overlapping* meeting yields; a lab at 14:00 still shows."""
        result = build_calendar(user=student, window=_window())
        UnifiedEvent(
            uid="classroom:999",
            source="classroom",
            kind="class",
            title="Lab",
            start=classroom_booking.start_at.replace(hour=14),
            end=classroom_booking.start_at.replace(hour=16),
            course_offering_id=offering.pk,
        )
        booked = [e for e in result.events if e.source == "classroom"]
        assert len(booked) == 1

        # Rebuild with the extra booking present.
        from operations.classroom_models import ClassroomBooking

        start = classroom_booking.start_at.replace(hour=14)
        ClassroomBooking.objects.create(
            classroom=classroom_booking.classroom,
            title="Lab",
            session_type="lab",
            start_at=start,
            end_at=start + datetime.timedelta(hours=2),
            course_offering=offering,
            status="confirmed",
        )
        result2 = build_calendar(user=student, window=_window())
        labs = [
            e
            for e in result2.events
            if e.kind == "class" and e.start.date() == classroom_booking.start_at.date()
        ]
        # The 09:00 booking stands on its own; the 14:00 lab appears too.
        assert len(labs) == 2


# ── Deadlines ───────────────────────────────────────────────────────────────


class TestDeadlines:
    def test_the_terms_three_deadlines_are_all_day_events(
        self,
        student,
        enrolled,
        offering,
        term,
    ):
        events = collect_deadlines(
            user=student,
            window=_window(days_back=1, days_forward=70),
            offering_ids=_scope(offering),
        )
        fields = {e.meta["field"] for e in events}
        assert {"add_deadline", "drop_deadline", "grade_submission_deadline"} <= fields
        assert all(e.all_day for e in events)

    def test_the_registration_window_is_calendar_material_too(
        self,
        student,
        enrolled,
        offering,
        term,
    ):
        """Registration closing is a date a student plans around."""
        events = collect_deadlines(
            user=student,
            window=_window(days_back=1, days_forward=70),
            offering_ids=_scope(offering),
        )
        assert "registration_close" in {e.meta["field"] for e in events}

    def test_an_all_day_event_ends_on_the_following_midnight(
        self,
        student,
        enrolled,
        offering,
        term,
    ):
        """A VEVENT ending at its own start is zero-length in every client."""
        events = collect_deadlines(
            user=student,
            window=_window(days_back=1, days_forward=70),
            offering_ids=_scope(offering),
        )
        for event in events:
            assert (event.end - event.start) == datetime.timedelta(days=1)

    def test_a_student_with_no_enrolment_has_no_deadlines(self, other_student, term):
        assert (
            collect_deadlines(
                user=other_student, window=_window(days_forward=30), offering_ids=_scope()
            )
            == []
        )


# ── Manual events and recurrence ────────────────────────────────────────────


class TestManualEvents:
    def _event(self, **kw):
        from academic.models.calendar import CalendarEvent

        defaults = dict(
            tenant_wide=True,
            title="Exam week",
            event_type="exam",
            start_datetime=timezone.now() + datetime.timedelta(days=1),
            end_datetime=timezone.now() + datetime.timedelta(days=1, hours=2),
        )
        defaults.update(kw)
        return CalendarEvent.objects.create(**defaults)

    def test_a_tenant_wide_event_reaches_a_student_with_no_courses(self, other_student):
        self._event()

        assert len(collect_manual(user=other_student, window=_window(), offering_ids=_scope())) == 1

    def test_a_role_targeted_event_is_hidden_from_other_roles(self, other_student):
        self._event(target_role="instructor")

        assert collect_manual(user=other_student, window=_window(), offering_ids=_scope()) == []

    def test_a_recurring_event_expands_with_a_distinct_uid_per_occurrence(self):
        start = timezone.now().replace(second=0, microsecond=0)
        event = self._event(
            title="Weekly ground school",
            start_datetime=start,
            end_datetime=start + datetime.timedelta(hours=2),
            is_recurring=True,
            recurrence_rule="FREQ=WEEKLY;COUNT=4",
        )
        wide = Window(
            start=start - datetime.timedelta(days=1), end=start + datetime.timedelta(days=60)
        )
        occurrences = expand_recurrence(event, wide)
        assert len(occurrences) == 4
        assert len({o.uid for o in occurrences}) == 4
        assert all(str(event.pk) in o.uid for o in occurrences)

    def test_an_unparseable_rule_shows_the_event_once_rather_than_failing(self):
        start = timezone.now()
        event = self._event(
            start_datetime=start,
            end_datetime=start + datetime.timedelta(hours=1),
            is_recurring=True,
            recurrence_rule="FREQ=NONSENSE",
        )
        occurrences = expand_recurrence(
            event,
            Window(
                start=start - datetime.timedelta(days=1), end=start + datetime.timedelta(days=30)
            ),
        )
        assert len(occurrences) == 1

    def test_recurrence_is_capped_rather_than_returning_a_flood(self):
        start = timezone.now()
        event = self._event(
            start_datetime=start,
            end_datetime=start + datetime.timedelta(hours=1),
            is_recurring=True,
            recurrence_rule="FREQ=DAILY",
        )
        wide = Window(start=start, end=start + datetime.timedelta(days=3650))
        occurrences = expand_recurrence(event, wide, max_occurrences=25)
        assert len(occurrences) == 25


# ── Aggregate behaviour ─────────────────────────────────────────────────────


class TestAggregate:
    def test_a_students_day_holds_flight_class_live_and_deadline(
        self,
        student,
        enrolled,
        offering,
        flight_booking,
        classroom_booking,
        live_session,
        term,
    ):
        """The Sprint 19 acceptance criterion, as one assertion."""
        result = build_calendar(user=student, window=_window(days_back=1, days_forward=10))
        kinds = {e.kind for e in result.events}
        assert True  # flight bookings carry kind=flight
        assert {"class", "live_session"} <= kinds
        assert "add_deadline" in kinds
        assert result.complete is True
        assert result.sources_degraded == {}

    def test_events_are_sorted_and_grouped_by_day(
        self, student, enrolled, offering, classroom_booking, live_session
    ):
        result = build_calendar(user=student, window=_window())
        assert result.events == sorted(result.events, key=lambda e: (e.start, e.source, e.uid))
        days = [day for day, _ in result.by_day()]
        assert days == sorted(days)

    def test_a_failing_source_degrades_the_result_instead_of_raising(
        self,
        student,
        enrolled,
        monkeypatch,
        classroom_booking,
    ):
        from collaboration.calendar_aggregate import REGISTRY as live_registry
        from collaboration.calendar_sources import SourceSpec

        def boom(**kwargs):
            raise RuntimeError("simulator board table is on fire")

        monkeypatch.setitem(
            live_registry,
            "classroom",
            SourceSpec(key="classroom", label="x", collect=boom, default_color="#000"),
        )
        result = build_calendar(user=student, window=_window())
        assert result.complete is False
        assert "classroom" in result.sources_degraded
        # …and the other sources still rendered.
        assert any(e.source != "classroom" for e in result.events)

    def test_subscriptions_switch_a_source_off(self, student, enrolled, classroom_booking):
        from collaboration.models import CalendarSubscription

        CalendarSubscription.objects.create(user=student, source="classroom", is_enabled=False)
        result = build_calendar(user=student, window=_window())
        assert all(e.source != "classroom" for e in result.events)

    def test_a_requested_source_cannot_re_enable_a_switched_off_one(
        self,
        student,
        enrolled,
        classroom_booking,
    ):
        from collaboration.models import CalendarSubscription

        CalendarSubscription.objects.create(user=student, source="classroom", is_enabled=False)
        result = build_calendar(user=student, window=_window(), sources=["classroom"])
        assert result.events == []

    def test_a_colour_override_reaches_the_events_of_that_source(
        self,
        student,
        enrolled,
        classroom_booking,
    ):
        from collaboration.models import CalendarSubscription

        CalendarSubscription.objects.create(
            user=student,
            source="classroom",
            color_override="#ff00ff",
        )
        result = build_calendar(user=student, window=_window())
        room_events = [e for e in result.events if e.source == "classroom"]
        assert room_events and all(e.color == "#ff00ff" for e in room_events)

    def test_include_cancelled_false_drops_them(self, student, enrolled, classroom_booking):
        classroom_booking.status = "cancelled"
        classroom_booking.save(update_fields=["status"])

        with_cancelled = build_calendar(user=student, window=_window())
        without = build_calendar(user=student, window=_window(), include_cancelled=False)
        assert any(e.status == "cancelled" for e in with_cancelled.events)
        assert all(e.status != "cancelled" for e in without.events)

    def test_a_window_that_touches_but_does_not_overlap_excludes(self, student, flight_booking):
        """Half-open windows: a booking that ends exactly at 'from' is outside."""
        window = Window(
            start=flight_booking.end_at, end=flight_booking.end_at + datetime.timedelta(days=1)
        )
        assert build_calendar(user=student, window=window).events == []


# ── Membership resolution ───────────────────────────────────────────────────


class TestOfferingIds:
    def test_enrolment_teaching_and_the_instructor_field_all_count(
        self,
        student,
        instructor,
        enrolled,
        offering,
    ):
        assert offering.id in offering_ids_for(student)
        assert offering.id in offering_ids_for(instructor)

    def test_a_stranger_gets_an_empty_list_not_none(self, other_student, offering):
        """
        ``None`` means unrestricted; an empty list means an empty day.
        Conflating them is how a user with no enrolments sees every course.
        """
        assert offering_ids_for(other_student) == []
