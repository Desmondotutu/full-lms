"""
Sprint 19 — the HTTP surface.

Two things this layer adds over the services, and both are tested here:

* **Flag gating.** Every new endpoint answers 403 with the flag key when the
  capability is off. This is the first sprint where a view consults the flag
  engine at all, so the off path is pinned as carefully as the on path.
* **Token and Basic authentication for the feeds.** An ICS subscription and a
  CalDAV client have no session cookie, so those three endpoints carry their
  own credential resolution — and a wrong token must be a 401, not a calendar.

Everything uses ``APIClient(SERVER_NAME="test.localhost")``: the suite pins
one known host so host-sensitive handling cannot turn any of these into a
routing failure.
"""

import base64
import datetime

import pytest
from django.test import Client
from django.utils import timezone
from rest_framework.test import APIClient

from collaboration.models import NotificationPreference, Post

pytestmark = pytest.mark.django_db

API = "/api/collaboration"
TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "AviationTest123!"


def _anon():
    return APIClient(SERVER_NAME=TEST_DOMAIN)


# ── Unified calendar ────────────────────────────────────────────────────────


class TestUnifiedCalendarEndpoint:
    def test_it_is_403_until_the_flag_is_on(self, student, enrolled, offering):
        c = APIClient(SERVER_NAME=TEST_DOMAIN)
        c.force_authenticate(student)
        r = c.get(f"{API}/calendar/unified/")
        assert r.status_code == 403
        assert r.json()["code"] == "feature_disabled"
        assert r.json()["feature"] == "calendar.unified"

    def test_it_returns_the_window_and_its_events(
        self,
        student,
        enrolled,
        offering,
        classroom_booking,
        live_session,
        enable_flags,
    ):
        enable_flags(calendar=True)
        c = APIClient(SERVER_NAME=TEST_DOMAIN)
        c.force_authenticate(student)
        r = c.get(f"{API}/calendar/unified/")
        assert r.status_code == 200
        body = r.json()
        assert body["complete"] is True
        assert {e["source"] for e in body["events"]} >= {"classroom", "live"}
        assert body["by_day"]

    def test_an_unreadable_from_is_a_400_not_a_silent_default(
        self,
        student,
        enrolled,
        offering,
        enable_flags,
    ):
        """
        Sprint 18 found two endpoints that ignored a mangled bound. This one
        refuses instead.
        """
        enable_flags(calendar=True)
        c = APIClient(SERVER_NAME=TEST_DOMAIN)
        c.force_authenticate(student)
        r = c.get(f"{API}/calendar/unified/?from=not-a-date")
        assert r.status_code == 400
        assert r.json()["field"] == "from"

    def test_a_decoded_utc_offset_is_accepted(
        self,
        student,
        enrolled,
        offering,
        enable_flags,
    ):
        """``+00:00`` in a query string arrives as a space; it still parses."""
        enable_flags(calendar=True)
        c = APIClient(SERVER_NAME=TEST_DOMAIN)
        c.force_authenticate(student)
        start = (timezone.now() - datetime.timedelta(days=1)).strftime(
            "%Y-%m-%dT%H:%M:%S+00:00",
        )
        end = (timezone.now() + datetime.timedelta(days=30)).strftime(
            "%Y-%m-%dT%H:%M:%S+00:00",
        )
        r = c.get(f"{API}/calendar/unified/", {"from": start, "to": end})
        assert r.status_code == 200

    def test_a_backwards_window_is_refused(self, student, enrolled, offering, enable_flags):
        enable_flags(calendar=True)
        c = APIClient(SERVER_NAME=TEST_DOMAIN)
        c.force_authenticate(student)
        r = c.get(f"{API}/calendar/unified/?from=2026-12-01&to=2026-01-01")
        assert r.status_code == 400

    def test_an_anonymous_caller_is_refused(self, enable_flags):
        enable_flags(calendar=True)
        assert _anon().get(f"{API}/calendar/unified/").status_code in (401, 403)


class TestCalendarSourcesEndpoint:
    def test_it_lists_every_source_with_its_label(
        self,
        student,
        enrolled,
        offering,
        enable_flags,
    ):
        enable_flags(calendar=True)
        c = APIClient(SERVER_NAME=TEST_DOMAIN)
        c.force_authenticate(student)
        r = c.get(f"{API}/calendar/sources/")
        assert r.status_code == 200
        keys = {s["key"] for s in r.json()["sources"]}
        assert keys == {"flight", "classroom", "live", "schedule", "deadline", "manual"}


class TestCalendarSubscriptions:
    def test_a_row_can_be_created_and_deleted(self, student, enrolled, offering, enable_flags):
        enable_flags(calendar=True)
        c = APIClient(SERVER_NAME=TEST_DOMAIN)
        c.force_authenticate(student)

        created = c.post(
            f"{API}/calendar/subscriptions/",
            {"source": "classroom", "is_enabled": False},
            format="json",
        )
        assert created.status_code == 201
        row_id = created.json()["id"]

        assert c.delete(f"{API}/calendar/subscriptions/{row_id}/").status_code == 204

    def test_an_unknown_source_is_a_400(self, student, enable_flags):
        enable_flags(calendar=True)
        c = APIClient(SERVER_NAME=TEST_DOMAIN)
        c.force_authenticate(student)
        r = c.post(f"{API}/calendar/subscriptions/", {"source": "telepathy"}, format="json")
        assert r.status_code == 400

    def test_the_list_is_scoped_to_the_caller(self, student, other_student, enable_flags):
        enable_flags(calendar=True)
        from collaboration.models import CalendarSubscription

        CalendarSubscription.objects.create(
            user=other_student,
            source="flight",
            is_enabled=False,
        )
        c = APIClient(SERVER_NAME=TEST_DOMAIN)
        c.force_authenticate(student)
        assert c.get(f"{API}/calendar/subscriptions/").json()["results"] == []


# ── ICS feed ────────────────────────────────────────────────────────────────


class TestICSFeed:
    def _token(self, user):
        from academic.models.integrations import CalendarFeedToken

        return CalendarFeedToken.objects.get_or_create(user=user)[0].token

    def test_a_token_subscriber_gets_a_calendar(
        self,
        student,
        enrolled,
        offering,
        classroom_booking,
        enable_flags,
    ):
        enable_flags(calendar=True)
        r = _anon().get(f"{API}/calendar/unified.ics?token={self._token(student)}")
        assert r.status_code == 200
        assert r["Content-Type"].startswith("text/calendar")
        assert r.content.decode().startswith("BEGIN:VCALENDAR")
        assert "classroom" in r.content.decode()

    def test_no_token_is_a_401_with_a_challenge(self, enable_flags):
        enable_flags(calendar=True)
        r = _anon().get(f"{API}/calendar/unified.ics")
        assert r.status_code == 401
        assert "WWW-Authenticate" in r

    def test_a_bad_token_is_refused(self, enable_flags):
        enable_flags(calendar=True)
        assert (
            _anon()
            .get(
                f"{API}/calendar/unified.ics?token=nonsense",
            )
            .status_code
            == 401
        )

    def test_basic_auth_works_for_clients_without_a_cookie(
        self,
        student,
        enrolled,
        offering,
        enable_flags,
    ):
        enable_flags(calendar=True)
        credentials = base64.b64encode(
            f"{student.email}:{TEST_PASSWORD}".encode(),
        ).decode()
        r = _anon().get(
            f"{API}/calendar/unified.ics",
            HTTP_AUTHORIZATION=f"Basic {credentials}",
        )
        assert r.status_code == 200

    def test_the_flag_off_means_403(self, student, enrolled):
        from ai.models import FeatureFlag

        FeatureFlag.objects.filter(key="calendar.unified").delete()
        r = _anon().get(f"{API}/calendar/unified.ics?token={self._token(student)}")
        assert r.status_code == 403

    def test_a_matching_etag_earns_a_304(self, student, enrolled, offering, enable_flags):
        enable_flags(calendar=True)
        url = f"{API}/calendar/unified.ics?token={self._token(student)}"
        first = _anon().get(url)
        second = _anon().get(url, HTTP_IF_NONE_MATCH=first["ETag"])
        assert second.status_code == 304


# ── CalDAV ──────────────────────────────────────────────────────────────────


class TestCalDAV:
    def _session(self, user):
        """
        A *plain Django* client with a real login.

        ``APIClient.force_authenticate`` sets the user on the DRF request
        object, which a plain ``View`` never sees — so these endpoints are
        exercised the way a calendar client authenticates: a session, a feed
        token, or HTTP Basic.
        """
        client = Client(SERVER_NAME=TEST_DOMAIN)
        client.force_login(user)
        return client

    def _token(self, user):
        from academic.models.integrations import CalendarFeedToken

        return CalendarFeedToken.objects.get_or_create(user=user)[0].token

    def test_options_advertises_calendar_access(
        self,
        student,
        enrolled,
        offering,
        enable_flags,
    ):
        enable_flags(calendar=True)
        r = self._session(student).options(f"{API}/caldav/")
        assert r.status_code == 200
        assert "calendar-access" in r["DAV"]
        assert "PROPFIND" in r["Allow"]

    def test_the_collection_is_a_synced_vcalendar(
        self, student, enrolled, offering, classroom_booking, enable_flags
    ):
        enable_flags(calendar=True)
        r = self._session(student).get(f"{API}/caldav/")
        assert r.status_code == 200
        body = r.content.decode()
        assert body.startswith("BEGIN:VCALENDAR")
        assert f"classroom-{classroom_booking.pk}.ics" not in body  # uids, not hrefs
        assert f"UID:classroom:{classroom_booking.pk}@aviatolms" in body
        assert r["ETag"]

    def test_the_collection_honours_an_etag(self, student, enrolled, offering, enable_flags):
        enable_flags(calendar=True)
        c = self._session(student)
        first = c.get(f"{API}/caldav/")
        assert first.status_code == 200
        second = c.get(f"{API}/caldav/", HTTP_IF_NONE_MATCH=first["ETag"])
        assert second.status_code == 304

    def test_the_collection_needs_a_credential(self, enable_flags):
        enable_flags(calendar=True)
        r = _anon().get(f"{API}/caldav/")
        assert r.status_code == 401
        assert "WWW-Authenticate" in r

    def test_an_unknown_object_is_a_404(
        self,
        student,
        enrolled,
        offering,
        enable_flags,
    ):
        enable_flags(calendar=True)
        r = self._session(student).get(f"{API}/caldav/flight-999999.ics")
        assert r.status_code == 404
        # …in the multistatus envelope a CalDAV client knows how to parse.
        assert "404 Not Found" in r.content.decode()


# ── Conversations ───────────────────────────────────────────────────────────


class TestConversationsAPI:
    def test_the_list_is_flag_gated(self, student, enrolled, offering):
        c = APIClient(SERVER_NAME=TEST_DOMAIN)
        c.force_authenticate(student)
        r = c.get(f"{API}/conversations/")
        assert r.status_code == 403
        assert r.json()["code"] == "feature_disabled"

    def test_a_student_can_open_a_discussion_and_post(
        self,
        student,
        enrolled,
        offering,
        enable_flags,
    ):
        enable_flags(conversations=True)
        c = APIClient(SERVER_NAME=TEST_DOMAIN)
        c.force_authenticate(student)

        created = c.post(
            f"{API}/conversations/",
            {
                "kind": "discussion",
                "title": "Lift and drag",
                "course_offering": offering.pk,
            },
            format="json",
        )
        assert created.status_code == 201
        conversation_id = created.json()["id"]

        posted = c.post(
            f"{API}/conversations/{conversation_id}/posts/",
            {"body": "Does lift cancel drag?"},
            format="json",
        )
        assert posted.status_code == 201
        assert posted.json()["author_name"]

    def test_a_locked_conversation_answers_409(self, student, enrolled, offering, enable_flags):
        enable_flags(conversations=True)
        c = APIClient(SERVER_NAME=TEST_DOMAIN)
        c.force_authenticate(student)
        created = c.post(
            f"{API}/conversations/",
            {
                "kind": "discussion",
                "title": "Closed",
                "course_offering": offering.pk,
            },
            format="json",
        )
        cid = created.json()["id"]
        assert c.post(f"{API}/conversations/{cid}/lock/", {}, format="json").status_code == 200

        r = c.post(f"{API}/conversations/{cid}/posts/", {"body": "still here?"}, format="json")
        assert r.status_code == 409

    def test_a_journal_is_absent_from_a_peers_listing(
        self,
        student,
        other_student,
        instructor,
        enrolled,
        offering,
        enable_flags,
    ):
        from academic.models.enrollment import Enrollment

        enable_flags(conversations=True)
        Enrollment.objects.create(student=other_student, course_offering=offering, status="active")
        writer = APIClient(SERVER_NAME=TEST_DOMAIN)
        writer.force_authenticate(other_student)
        writer.post(
            f"{API}/conversations/",
            {
                "kind": "journal",
                "title": "Private log",
                "course_offering": offering.pk,
            },
            format="json",
        )

        c = APIClient(SERVER_NAME=TEST_DOMAIN)
        c.force_authenticate(student)
        listed = c.get(f"{API}/conversations/")
        titles = [row["title"] for row in listed.json()["results"]]
        assert "Private log" not in titles

    def test_a_participants_only_conversation_is_404_for_a_fellow_student(
        self,
        student,
        other_student,
        instructor,
        enrolled,
        offering,
        enable_flags,
    ):
        """
        A course-wide discussion is visible to every member — correctly. The
        case that must *not* be readable is a participants-scoped one: asking
        for it by id has to be a 404, not an empty 200.
        """
        from academic.models.enrollment import Enrollment

        enable_flags(conversations=True)
        Enrollment.objects.create(student=other_student, course_offering=offering, status="active")
        c = APIClient(SERVER_NAME=TEST_DOMAIN)
        c.force_authenticate(other_student)
        created = c.post(
            f"{API}/conversations/",
            {
                "kind": "discussion",
                "title": "Exam board",
                "course_offering": offering.pk,
                "visibility": "participants",
                "participant_ids": [other_student.pk],
            },
            format="json",
        ).json()

        outsider = APIClient(SERVER_NAME=TEST_DOMAIN)
        outsider.force_authenticate(student)
        r = outsider.get(f"{API}/conversations/{created['id']}/")
        assert r.status_code == 404

    def test_a_wiki_saves_revisions_and_restores_by_appending(
        self,
        instructor,
        offering,
        enable_flags,
    ):
        enable_flags(conversations=True)
        c = APIClient(SERVER_NAME=TEST_DOMAIN)
        c.force_authenticate(instructor)
        wiki = c.post(
            f"{API}/conversations/",
            {
                "kind": "wiki",
                "title": "Notes",
                "course_offering": offering.pk,
            },
            format="json",
        ).json()

        first = c.post(
            f"{API}/conversations/{wiki['id']}/save-revision/", {"body": "original"}, format="json"
        )
        assert first.status_code == 201
        assert first.json()["number"] == 1

        c.post(
            f"{API}/conversations/{wiki['id']}/save-revision/", {"body": "mistake"}, format="json"
        )

        restored = c.post(
            f"{API}/conversations/{wiki['id']}/restore-revision/", {"number": 1}, format="json"
        )
        assert restored.status_code == 201
        assert restored.json()["number"] == 3
        assert restored.json()["body"] == "original"

        history = c.get(f"{API}/conversations/{wiki['id']}/revisions/").json()
        assert [row["number"] for row in history] == [3, 2, 1]

    def test_an_enrolled_student_may_not_restore_a_revision(
        self,
        student,
        instructor,
        enrolled,
        offering,
        enable_flags,
    ):
        """
        Reading a wiki must not imply rewriting it.

        Regression: restore_revision() reached save_revision(), which gates on
        can_post — and can_post is "anyone who can read a course wiki". A plain
        student could therefore revert the instructor's notes. can_moderate's
        own docstring lists "restore a revision" as a moderator action; the
        sibling test only ever authenticated as the instructor, so it saw the
        happy path and nothing else.
        """
        enable_flags(conversations=True)
        owner = APIClient(SERVER_NAME=TEST_DOMAIN)
        owner.force_authenticate(instructor)
        wiki = owner.post(
            f"{API}/conversations/",
            {
                "kind": "wiki",
                "title": "Notes",
                "course_offering": offering.pk,
            },
            format="json",
        ).json()
        first = owner.post(
            f"{API}/conversations/{wiki['id']}/save-revision/", {"body": "original"}, format="json"
        ).json()
        owner.post(
            f"{API}/conversations/{wiki['id']}/save-revision/", {"body": "corrected"}, format="json"
        )

        # The student may read it...
        reader = APIClient(SERVER_NAME=TEST_DOMAIN)
        reader.force_authenticate(student)
        assert reader.get(f"{API}/conversations/{wiki['id']}/").status_code == 200
        assert (
            reader.post(
                f"{API}/conversations/{wiki['id']}/save-revision/",
                {"body": "student edit"},
                format="json",
            ).status_code
            == 201
        )

        # ...but must not be able to roll the page back.
        r = reader.post(
            f"{API}/conversations/{wiki['id']}/restore-revision/",
            {"number": first["number"]},
            format="json",
        )
        assert r.status_code == 403, r.content

        current = owner.get(f"{API}/conversations/{wiki['id']}/revisions/").json()
        assert current[0]["body"] == "student edit"
        assert current[0]["summary"] != f"Restored revision {first['number']}"

    def test_a_post_can_be_deleted_and_stays_soft_deleted(
        self,
        student,
        enrolled,
        offering,
        enable_flags,
    ):
        enable_flags(conversations=True)
        c = APIClient(SERVER_NAME=TEST_DOMAIN)
        c.force_authenticate(student)
        conversation = c.post(
            f"{API}/conversations/",
            {
                "kind": "discussion",
                "title": "T",
                "course_offering": offering.pk,
            },
            format="json",
        ).json()
        post = c.post(
            f"{API}/conversations/{conversation['id']}/posts/", {"body": "oops"}, format="json"
        ).json()

        r = c.post(f"{API}/posts/{post['id']}/delete/", {}, format="json")
        assert r.status_code == 200
        assert r.json()["is_deleted"] is True
        assert Post.objects.filter(pk=post["id"]).exists()


# ── Notification preferences ────────────────────────────────────────────────


class TestNotificationPreferences:
    def test_the_matrix_is_returned_with_defaults(self, student, enable_flags):
        enable_flags(conversations=True)
        c = APIClient(SERVER_NAME=TEST_DOMAIN)
        c.force_authenticate(student)
        r = c.get(f"{API}/notification-preferences/")
        assert r.status_code == 200
        body = r.json()
        assert set(body["matrix"]) == {c.value for c in NotificationPreference.Category}
        assert body["channels"] == ["in_app", "email", "push", "sms"]

    def test_writing_one_cell_leaves_the_others_alone(self, student, enable_flags):
        enable_flags(conversations=True)
        c = APIClient(SERVER_NAME=TEST_DOMAIN)
        c.force_authenticate(student)
        r = c.put(
            f"{API}/notification-preferences/",
            {
                "preferences": [
                    {"category": "calendar", "channel": "email", "is_enabled": False},
                ],
            },
            format="json",
        )
        assert r.status_code == 200
        assert NotificationPreference.objects.filter(
            user=student,
            category="calendar",
            channel="email",
            is_enabled=False,
        ).exists()
        assert not NotificationPreference.objects.filter(
            user=student,
            category="grading",
        ).exists()

    def test_quiet_hours_round_trip(self, student, enable_flags):
        enable_flags(conversations=True)
        c = APIClient(SERVER_NAME=TEST_DOMAIN)
        c.force_authenticate(student)
        c.put(
            f"{API}/notification-preferences/",
            {
                "preferences": [
                    {
                        "category": "conversation",
                        "channel": "email",
                        "is_enabled": True,
                        "quiet_start": "22:00:00",
                        "quiet_end": "06:00:00",
                    }
                ],
            },
            format="json",
        )
        cell = c.get(f"{API}/notification-preferences/").json()["matrix"]["conversation"]["email"]
        assert cell["quiet_start"] == "22:00"
        assert cell["quiet_end"] == "06:00"

    def test_a_non_list_payload_is_a_400(self, student, enable_flags):
        enable_flags(conversations=True)
        c = APIClient(SERVER_NAME=TEST_DOMAIN)
        c.force_authenticate(student)
        r = c.put(f"{API}/notification-preferences/", {"preferences": {}}, format="json")
        assert r.status_code == 400


# ── Push devices ────────────────────────────────────────────────────────────


class TestPushDevices:
    def test_registration_is_flag_gated(self, student):
        c = APIClient(SERVER_NAME=TEST_DOMAIN)
        c.force_authenticate(student)
        assert c.get(f"{API}/push/devices/").status_code == 403

    def test_a_device_registers_and_lists(self, student, enable_flags):
        enable_flags(push=True)
        c = APIClient(SERVER_NAME=TEST_DOMAIN)
        c.force_authenticate(student)
        created = c.post(
            f"{API}/push/devices/", {"token": "tok-1", "platform": "ios"}, format="json"
        )
        assert created.status_code == 201
        assert len(c.get(f"{API}/push/devices/").json()) == 1

    def test_a_bad_platform_is_a_400(self, student, enable_flags):
        enable_flags(push=True)
        c = APIClient(SERVER_NAME=TEST_DOMAIN)
        c.force_authenticate(student)
        r = c.post(
            f"{API}/push/devices/", {"token": "tok", "platform": "smoke-signal"}, format="json"
        )
        assert r.status_code == 400

    def test_another_users_device_cannot_be_deleted(self, student, other_student, enable_flags):
        from collaboration.push import register_device

        enable_flags(push=True)
        theirs = register_device(user=other_student, token="t", platform="ios")
        c = APIClient(SERVER_NAME=TEST_DOMAIN)
        c.force_authenticate(student)
        assert c.delete(f"{API}/push/devices/{theirs.pk}/").status_code == 404


# ── Agent tools ─────────────────────────────────────────────────────────────


class TestAgentToolEndpoint:
    def test_the_list_is_empty_without_the_flag(self, student):
        c = APIClient(SERVER_NAME=TEST_DOMAIN)
        c.force_authenticate(student)
        r = c.get(f"{API}/agent-tools/")
        assert r.status_code == 403

    def test_the_list_carries_schemas(self, student, enable_flags):
        enable_flags(agent_tools=True)
        c = APIClient(SERVER_NAME=TEST_DOMAIN)
        c.force_authenticate(student)
        body = c.get(f"{API}/agent-tools/").json()
        names = {tool["name"] for tool in body["tools"]}
        assert {"get_my_schedule", "search_conversations"} <= names

    def test_calling_a_tool_returns_its_result(
        self, student, enrolled, offering, flight_booking, enable_flags
    ):
        enable_flags(agent_tools=True, calendar=True)
        c = APIClient(SERVER_NAME=TEST_DOMAIN)
        c.force_authenticate(student)
        r = c.post(
            f"{API}/agent-tools/",
            {
                "name": "get_my_schedule",
                "arguments": {"days": 3},
            },
            format="json",
        )
        assert r.status_code == 200
        assert r.json()["result"]["events"]

    def test_a_refusal_is_reported_with_its_code(self, student, enable_flags):
        enable_flags(agent_tools=True)
        c = APIClient(SERVER_NAME=TEST_DOMAIN)
        c.force_authenticate(student)
        r = c.post(
            f"{API}/agent-tools/",
            {
                "name": "reply_to_conversation",
                "arguments": {"conversation_id": 1},
            },
            format="json",
        )
        assert r.status_code in (400, 403)
        assert r.json()["code"] in ("invalid_arguments", "not_found")

    def test_a_missing_name_is_a_400(self, student, enable_flags):
        enable_flags(agent_tools=True)
        c = APIClient(SERVER_NAME=TEST_DOMAIN)
        c.force_authenticate(student)
        assert c.post(f"{API}/agent-tools/", {}, format="json").status_code == 400
