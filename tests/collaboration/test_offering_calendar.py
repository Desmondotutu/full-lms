"""
The course calendar endpoint — ``GET /api/offerings/<id>/calendar/``.

The Calendar tab's own view, not the personal day view. What it has to get
right: the offering's published timetable actually appears, ``?sources=``
narrows what is collected, one failing adapter degrades the response instead
of failing it, and the ``editable`` flag only promises an edit the caller may
actually perform (this section's events, to its staff).
"""

import datetime
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import pytest
from django.conf import settings
from django.utils import timezone

from academic.models.calendar import CalendarEvent
from collaboration.calendar_sources import REGISTRY, SourceSpec

pytestmark = pytest.mark.django_db


# ── Helpers ─────────────────────────────────────────────────────────────────


def _query(**overrides):
    """A window the view accepts: 21 days, well inside the 62-day cap."""
    start = timezone.now() - datetime.timedelta(days=1)
    params = {
        "from": start.isoformat(),
        "to": (start + datetime.timedelta(days=21)).isoformat(),
    }
    params.update(overrides)
    return urlencode(params)


def _get(api_client, user, offering, **overrides):
    return api_client(user).get(f"/api/offerings/{offering.pk}/calendar/?{_query(**overrides)}")


def _by_uid(payload, uid):
    matches = [e for e in payload["events"] if e["uid"] == uid]
    assert matches, f"{uid} missing from {[e['uid'] for e in payload['events']]}"
    return matches[0]


# ── Rows authored against the offering ──────────────────────────────────────


@pytest.fixture
def authored_event(offering, instructor):
    """A class event this section's staff wrote — the editable case."""
    start = (timezone.now() + datetime.timedelta(days=3)).replace(
        hour=10,
        minute=0,
        second=0,
        microsecond=0,
    )
    return CalendarEvent.objects.create(
        course_offering=offering,
        tenant_wide=False,
        title="Mid-term review",
        event_type="class_session",
        start_datetime=start,
        end_datetime=start + datetime.timedelta(hours=2),
        created_by=instructor,
    )


@pytest.fixture
def tenant_event():
    """An institution-wide holiday — visible here, but not this course's to edit."""
    start = (timezone.now() + datetime.timedelta(days=4)).replace(
        hour=0,
        minute=0,
        second=0,
        microsecond=0,
    )
    return CalendarEvent.objects.create(
        tenant_wide=True,
        title="Founders' Day",
        event_type="holiday",
        all_day=True,
        start_datetime=start,
        end_datetime=start + datetime.timedelta(days=1),
    )


# ── The timetable source ────────────────────────────────────────────────────


class TestPublishedTimetable:
    def test_a_compact_timetable_code_reaches_the_course_calendar(
        self,
        api_client,
        instructor,
        offering,
    ):
        """
        ``slots="MWF"`` is how the timetable is seeded, and the parser could
        not read it — the course calendar came back with no classes at all.
        """
        offering.schedule_days = "MWF"
        offering.save(update_fields=["schedule_days"])

        payload = _get(api_client, instructor, offering).json()

        assert "schedule" in payload["sources_queried"]
        classes = [e for e in payload["events"] if e["source"] == "schedule"]
        assert classes, "a published MWF timetable must appear on the calendar"
        assert all(e["course_offering_id"] == offering.pk for e in classes)
        assert classes[0]["meta"]["synthetic"] is True


# ── One clock ──────────────────────────────────────────────────────────────


class TestCampusTime:
    """
    Every instant on the tab is read in one zone: the campus, which the payload
    names. A timetable says 10:00 — it does not say "10:00 wherever the reader
    is", and the tab used to format in the browser's zone, so a 10:00 class
    showed as 11:00 one timezone over.
    """

    def test_the_payload_names_the_zone_its_instants_are_read_in(
        self,
        api_client,
        instructor,
        offering,
    ):
        payload = _get(api_client, instructor, offering).json()

        assert payload["timezone"] == settings.TIME_ZONE

    def test_a_ten_oclock_class_is_ten_oclock_in_that_zone(
        self,
        api_client,
        instructor,
        offering,
    ):
        offering.schedule_days = "Mon Tue Wed Thu Fri"
        offering.schedule_start_time = datetime.time(10, 0)
        offering.schedule_end_time = datetime.time(11, 0)
        offering.save(
            update_fields=[
                "schedule_days",
                "schedule_start_time",
                "schedule_end_time",
            ]
        )

        payload = _get(api_client, instructor, offering).json()

        classes = [e for e in payload["events"] if e["source"] == "schedule"]
        assert classes, "the published timetable must appear"
        start = datetime.datetime.fromisoformat(classes[0]["start"].replace("Z", "+00:00"))
        campus = start.astimezone(ZoneInfo(payload["timezone"]))
        assert (campus.hour, campus.minute) == (10, 0)

    def test_an_authored_event_keeps_its_wall_clock(
        self,
        api_client,
        instructor,
        offering,
    ):
        """The form writes the picked wall clock; the calendar reads it back."""
        from academic.models.calendar import CalendarEvent

        start = timezone.make_aware(
            datetime.datetime.combine(
                timezone.localdate() + datetime.timedelta(days=2),
                datetime.time(14, 30),
            )
        )
        event = CalendarEvent.objects.create(
            course_offering=offering,
            tenant_wide=False,
            title="Office hour",
            event_type="class_session",
            start_datetime=start,
            end_datetime=start + datetime.timedelta(hours=1),
            created_by=instructor,
        )

        payload = _get(api_client, instructor, offering).json()

        row = _by_uid(payload, f"manual:{event.pk}")
        start = datetime.datetime.fromisoformat(row["start"].replace("Z", "+00:00"))
        assert start.astimezone(ZoneInfo(payload["timezone"])).strftime("%H:%M") == "14:30"


# ── The sources parameter ───────────────────────────────────────────────────


class TestSourcesParameter:
    def test_it_narrows_the_calendar_to_the_named_sources(
        self,
        api_client,
        instructor,
        offering,
        authored_event,
    ):
        payload = _get(api_client, instructor, offering, sources="manual").json()

        assert payload["sources_queried"] == ["manual"]
        assert payload["events"]
        assert {e["source"] for e in payload["events"]} == {"manual"}
        assert _by_uid(payload, f"manual:{authored_event.pk}")["title"] == "Mid-term review"

    def test_a_source_this_calendar_does_not_show_is_ignored(
        self,
        api_client,
        instructor,
        offering,
    ):
        """``flight`` is a personal booking; asking for it here is not an error."""
        payload = _get(api_client, instructor, offering, sources="flight,deadline").json()

        assert payload["sources_queried"] == ["deadline"]


# ── Degradation ─────────────────────────────────────────────────────────────


class TestDegradedSource:
    def test_one_failing_adapter_degrades_instead_of_failing(
        self,
        api_client,
        instructor,
        offering,
        monkeypatch,
    ):
        def boom(**_):
            raise RuntimeError("exam office is down")

        monkeypatch.setitem(
            REGISTRY,
            "deadline",
            SourceSpec(
                key="deadline",
                label="Exam & term deadlines",
                collect=boom,
                default_color="#dc2626",
            ),
        )

        response = _get(api_client, instructor, offering)

        assert response.status_code == 200
        payload = response.json()
        assert "deadline" in payload["sources_degraded"]
        assert "RuntimeError" in payload["sources_degraded"]["deadline"]
        assert payload["complete"] is False
        assert "deadline" not in payload["sources_queried"]
        # The rest of the calendar still answers.
        assert [e for e in payload["events"] if e["source"] == "schedule"]


# ── Which section is the viewer's ───────────────────────────────────────────


class TestViewerSection:
    """
    ``viewer_role`` on the offerings list — what the tab opens by default.

    The list is every section of the course in whatever order the database
    returns, so the tab needs the caller's own row rather than the first one.
    """

    def test_each_section_reports_the_callers_own_role(
        self,
        api_client,
        student,
        enrolled,
        offering,
        instructor,
    ):
        def roles(user):
            payload = api_client(user).get(f"/api/offerings/?course_id={offering.course_id}").json()
            rows = payload.get("results", payload) if isinstance(payload, dict) else payload
            return {row["id"]: row["viewer_role"] for row in rows}

        assert roles(student)[offering.pk] == "student"
        assert roles(instructor)[offering.pk] == "instructor"


# ── The editable flag ───────────────────────────────────────────────────────


class TestEditableFlag:
    def test_staff_may_edit_this_sections_events_but_not_the_tenants(
        self,
        api_client,
        instructor,
        offering,
        authored_event,
        tenant_event,
    ):
        payload = _get(api_client, instructor, offering).json()

        assert payload["can_edit"] is True

        mine = _by_uid(payload, f"manual:{authored_event.pk}")
        assert mine["id"] == authored_event.pk
        assert mine["editable"] is True

        holiday = _by_uid(payload, f"manual:{tenant_event.pk}")
        assert holiday["id"] == tenant_event.pk
        assert holiday["editable"] is False, "a tenant-wide holiday is not this course's"

    def test_a_learner_reads_the_calendar_but_edits_nothing(
        self,
        api_client,
        student,
        enrolled,
        offering,
        authored_event,
    ):
        payload = _get(api_client, student, offering).json()

        assert payload["can_edit"] is False
        mine = _by_uid(payload, f"manual:{authored_event.pk}")
        assert mine["editable"] is False

    def test_teaching_one_section_does_not_staff_another(
        self,
        api_client,
        instructor,
        offering,
        course,
        term,
    ):
        """Section A's instructor is not section B's staff.

        ``can_edit`` used to be the caller's standing in the *course*, so an
        instructor who switched the Calendar tab to a section they do not
        teach kept the authoring controls. Staff-ness is per offering.
        """
        from academic.models.course import CourseOffering

        other_section = CourseOffering.objects.create(
            course=course,
            term=term,
            section="B",
            instructor=None,
            status="published",
        )

        payload = _get(api_client, instructor, other_section).json()

        # Still a member of the course — the calendar renders — but nothing
        # here is theirs to author.
        assert payload["can_edit"] is False


# ── The subscription feed ───────────────────────────────────────────────────


class TestSubscriptionFeed:
    """
    ``GET /api/offerings/<id>/calendar.ics`` — the tab's rows, no session.

    A calendar app cannot log in, so the URL carries the caller's feed token;
    the feed then has to answer the same membership question the JSON view
    does, because the token outlives a change of enrolment.
    """

    def _token(self, user):
        from academic.models.integrations import CalendarFeedToken

        return CalendarFeedToken.objects.get_or_create(user=user)[0].token

    def _url(self, offering, user=None):
        base = f"/api/offerings/{offering.pk}/calendar.ics"
        return f"{base}?token={self._token(user)}" if user is not None else base

    def test_the_payload_offers_a_token_carrying_feed_url(
        self,
        api_client,
        instructor,
        offering,
    ):
        payload = _get(api_client, instructor, offering).json()

        assert payload["feed_url"].startswith("http")
        assert payload["feed_url"].endswith(
            f"/api/offerings/{offering.pk}/calendar.ics?token={self._token(instructor)}"
        )

    def test_a_subscriber_gets_the_sections_timetable(
        self,
        instructor,
        offering,
    ):
        from django.test import Client

        response = Client().get(self._url(offering, instructor))

        assert response.status_code == 200
        assert response["Content-Type"].startswith("text/calendar")
        body = response.content.decode()
        assert body.startswith("BEGIN:VCALENDAR")
        assert body.rstrip().endswith("END:VCALENDAR")
        assert "BEGIN:VEVENT" in body
        assert "X-AVIATO-SOURCE:schedule" in body

    def test_an_unchanged_feed_costs_a_304(self, instructor, offering):
        from django.test import Client

        url = self._url(offering, instructor)
        client = Client()
        first = client.get(url)
        again = client.get(url, HTTP_IF_NONE_MATCH=first["ETag"])

        assert again.status_code == 304
        assert again.content == b""

    def test_a_token_holder_who_left_the_course_is_refused(
        self,
        other_student,
        offering,
    ):
        from django.test import Client

        response = Client().get(self._url(offering, other_student))

        assert response.status_code == 403

    def test_no_credentials_is_a_401(self, offering):
        from django.test import Client

        response = Client().get(self._url(offering))

        assert response.status_code == 401
        assert "Basic" in response["WWW-Authenticate"]

    def test_the_role_permission_is_required_as_well_as_membership(
        self,
        instructor,
        offering,
        monkeypatch,
    ):
        """A token outlives a role change, so the feed checks the same
        ``COURSE_VIEW`` gate the JSON view's decorator applies."""
        from django.test import Client

        from academic.api import calendar_views

        monkeypatch.setattr(calendar_views, "has_permission", lambda *_: False)

        response = Client().get(self._url(offering, instructor))

        assert response.status_code == 403

    def test_a_degraded_source_is_named_on_the_feed(
        self,
        instructor,
        offering,
        monkeypatch,
    ):
        """An ICS body cannot carry ``sources_degraded``; a silent gap would
        read as 'nothing scheduled', so the failure rides a header."""
        from django.test import Client

        from collaboration.calendar_sources import REGISTRY, SourceSpec

        def boom(**_):
            raise RuntimeError("exam office is down")

        monkeypatch.setitem(
            REGISTRY,
            "deadline",
            SourceSpec(
                key="deadline",
                label="Exam & term deadlines",
                collect=boom,
                default_color="#dc2626",
            ),
        )

        response = Client().get(self._url(offering, instructor))

        assert response.status_code == 200
        assert response["X-AVIATO-DEGRADED"] == "deadline"
        assert "X-AVIATO-SOURCE:schedule" in response.content.decode()
