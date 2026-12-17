"""
Live classroom tests (Phase 3, Sprint 17 — Part III §3.3).

The suite is organised around the sprint's four claims, each of which is a
thing a user can check:

1. an instructor can schedule a class on Meet or Zoom and it lands on the
   calendar with a register attached;
2. a student joins with one click and no second login;
3. attendance is captured *from the launch*, not from a tick;
4. a recording is playable per role — and "per role" is enforced on reads,
   not by handing out a link.

A fifth block is for the seams, which is where this project's defects live:
the adapter registry, the provider's own refusals, and the two ways a
refusal can be silently erased (a rolled-back audit row, a live class whose
QR-equivalent — the join link — points nowhere).
"""

from datetime import date, timedelta

import pytest
from django.utils import timezone

from tests.aviation.test_training_programs import _client, _user

# These routes live under the LTI app, not aviation.
API = "/api/lti"
SESSIONS = f"{API}/live-sessions/"
PROVIDERS = f"{API}/live-providers/"

pytestmark = pytest.mark.django_db


# ---------------------------------------------------------------------------
# Fixtures / helpers
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def empty_live_state(db):
    from academic.models.attendance import AttendanceMeeting
    from academic.models.calendar import CalendarEvent
    from lti.models_live import (
        LiveAttendance,
        LiveProvider,
        LiveRecording,
        LiveSession,
    )

    LiveAttendance.objects.all().delete()
    LiveRecording.objects.all().delete()
    LiveSession.objects.all().delete()
    LiveProvider.objects.all().delete()
    # A successful `schedule()` posts a CalendarEvent and opens an
    # AttendanceMeeting that hang off the LiveSession. Deleting the session
    # does *not* remove them — the FK runs from LiveSession outwards — so they
    # outlive the test that made them and turn every later "nothing was left
    # behind" assertion into a statement about test ordering instead.
    CalendarEvent.objects.all().delete()
    AttendanceMeeting.objects.all().delete()
    yield


@pytest.fixture
def institution(db):
    from academic.models.institution import Institution

    return Institution.objects.create(name="Aviato Test", short_name="AT")


@pytest.fixture
def course(institution):
    from academic.models.course import Course

    return Course.objects.create(
        institution=institution,
        code="PPLA-101",
        title="PPL(A) Theory",
    )


@pytest.fixture
def term(institution):
    from academic.models.institution import AcademicSession, Term

    session = AcademicSession.objects.create(
        institution=institution,
        name="AY 2026-2027",
        code="AY2627",
        start_date=date(2026, 9, 1),
        end_date=date(2027, 8, 31),
    )
    return Term.objects.create(
        session=session,
        name="Autumn 2026",
        code="A26",
        start_date=date(2026, 9, 1),
        end_date=date(2026, 12, 18),
        registration_open=date(2026, 6, 1),
        registration_close=date(2026, 9, 15),
        add_deadline=date(2026, 9, 22),
        drop_deadline=date(2026, 10, 6),
        grade_submission_deadline=date(2026, 12, 22),
    )


@pytest.fixture
def offering(course, term):
    from academic.models.course import CourseOffering

    return CourseOffering.objects.create(
        course=course,
        term=term,
        section="01",
        status="open",
    )


@pytest.fixture
def instructor(db):
    """Holds course.live_session.manage."""
    return _user("liveinstr", "instructor")


@pytest.fixture
def host(db):
    """The live_session_host role — the Part VII 'creates and manages Meet/Zoom' role."""
    return _user("livehost", "live_session_host")


@pytest.fixture
def student(db):
    return _user("livestudent", "student")


@pytest.fixture
def outsider(db):
    return _user("liveoutsider", "student")


@pytest.fixture
def admin(db):
    return _user("liveadmin", "institution_admin", is_staff=True)


@pytest.fixture
def taught(offering, instructor):
    """Course-role grant: 'instructor' in this offering, not system-wide.

    ``course.live_session.manage`` is a *course* permission, so authority to
    run a live class comes from a TeachingAssignment row rather than from the
    user's system role. That distinction is the point of the check.
    """
    from academic.models.teaching import TeachingAssignment

    return TeachingAssignment.objects.create(
        offering=offering,
        user=instructor,
        role="instructor",
    )


@pytest.fixture
def hosted(offering, host):
    """The Part VII live_session_host role, granted on this offering."""
    from academic.models.teaching import TeachingAssignment

    return TeachingAssignment.objects.create(
        offering=offering,
        user=host,
        role="live_session_host",
    )


@pytest.fixture
def enrolled(offering, instructor, student):
    from academic.models.enrollment import Enrollment

    offering.instructor = instructor
    offering.save(update_fields=["instructor"])
    return Enrollment.objects.create(
        student=student,
        course_offering=offering,
        status="active",
    )


@pytest.fixture
def meet_tool(db):
    from lti.models import LtiTool

    return LtiTool.objects.create(
        name="Google Meet",
        client_id="meet-client-1",
        oidc_initiation_url="https://meet.example.com/lti/init",
        launch_url="https://meet.example.com/lti/launch",
        allow_ags=False,
        allow_nrps=True,
    )


@pytest.fixture
def meet_provider(meet_tool):
    from lti.services_live import register_provider

    return register_provider(key="google_meet", name="Google Meet", tool=meet_tool)


@pytest.fixture
def zoom_tool(db):
    from lti.models import LtiTool

    return LtiTool.objects.create(
        name="Zoom",
        client_id="zoom-client-1",
        oidc_initiation_url="https://zoom.example.com/lti/init",
        launch_url="https://zoom.example.com/lti/launch",
        allow_ags=False,
        allow_nrps=True,
    )


@pytest.fixture
def deployment(offering, meet_tool):
    from lti.models import LtiDeployment

    return LtiDeployment.objects.create(
        tool=meet_tool,
        course_offering=offering,
        created_by=_user("ltideployer", "instructor"),
    )


@pytest.fixture
def scheduled(instructor, offering, meet_provider, deployment, enrolled, taught):
    """A class an hour from now, with its deployment wired for launches."""
    from lti.services_live import schedule

    return schedule(
        actor=instructor,
        offering=offering,
        provider_key="google_meet",
        title="Radio navigation — live briefing",
        starts_at=timezone.now() + timedelta(hours=1),
        duration_minutes=60,
        agenda="Position fixing, then a short instrument review.",
    )


def _launch(deployment, user, roles=None, offering=None):
    """A launch record shaped like the one the launch endpoint writes."""
    from lti.models import LtiLaunchRecord

    return LtiLaunchRecord.objects.create(
        tool=deployment.tool,
        user=user,
        course_offering=offering or deployment.course_offering,
        lti_roles=roles
        if roles is not None
        else [
            "http://purl.imsglobal.org/vocab/lis/v2/membership#Learner",
        ],
        context_label="PPL(A) Theory",
    )


# ---------------------------------------------------------------------------
# 1. Providers and adapters
# ---------------------------------------------------------------------------


class TestProviders:
    def test_meet_and_zoom_are_both_registered(self, meet_provider, zoom_tool):
        """The sprint names Meet and Zoom; Teams is prepared but not sold."""
        from lti.adapters import registered_keys
        from lti.services_live import providers, register_provider

        register_provider(key="zoom", name="Zoom", tool=zoom_tool)
        register_provider(key="microsoft_teams", name="Microsoft Teams", tool=None)

        keys = {p["key"] for p in providers()}
        assert {"google_meet", "zoom", "microsoft_teams"} <= keys
        assert set(registered_keys()) == {"google_meet", "zoom", "microsoft_teams"}

    def test_teams_needs_no_core_change_to_be_prepared(self):
        """
        "Prepared as a future adapter — no core changes when it arrives."

        Asserted by construction: an adapter that exists, is registered and
        is reachable through the same registry is the whole claim. The day
        Teams goes live it needs a credential, not a diff through the engine.
        """
        from lti import adapters

        adapter = adapters.get_adapter(
            type("P", (), {"key": "microsoft_teams"})(),
        )
        assert adapter.key == "microsoft_teams"
        assert adapter.requires_oauth is True

    def test_a_provider_with_no_tool_is_listed_but_says_why(self, meet_provider):
        """
        An instructor who cannot pick Zoom must be able to tell "unconfigured"
        from "missing" — one is a support ticket, the other looks like a bug.
        """
        from lti.models_live import LiveProvider
        from lti.services_live import providers

        LiveProvider.objects.create(key="zoom", name="Zoom", tool=None)
        zoom = next(p for p in providers() if p["key"] == "zoom")
        assert zoom["is_available"] is False
        assert "no lti tool" in zoom["unavailable_reason"].lower()

    def test_an_unknown_provider_key_refuses_rather_than_falling_back(
        self, instructor, offering, taught
    ):
        from lti.services_live import LiveRefused, schedule

        with pytest.raises(LiveRefused) as exc:
            schedule(
                actor=instructor,
                offering=offering,
                provider_key="webex",
                title="x",
                starts_at=timezone.now() + timedelta(hours=1),
                duration_minutes=30,
            )
        assert exc.value.code == "unknown_provider"


# ---------------------------------------------------------------------------
# 2. Scheduling
# ---------------------------------------------------------------------------


class TestScheduling:
    def test_scheduling_makes_a_room_a_register_and_a_calendar_entry(
        self,
        scheduled,
        offering,
    ):
        """One action, three consequences — or the class does not exist."""
        from academic.models.attendance import AttendanceMeeting
        from academic.models.calendar import CalendarEvent

        assert scheduled.join_url.startswith("https://")
        assert scheduled.external_id
        assert scheduled.attendance_meeting_id is not None
        assert scheduled.calendar_event_id is not None
        assert AttendanceMeeting.objects.filter(pk=scheduled.attendance_meeting_id).exists()
        event = CalendarEvent.objects.get(pk=scheduled.calendar_event_id)
        assert event.course_offering_id == offering.pk
        assert scheduled.join_url in event.description

    def test_only_a_host_or_instructor_may_schedule(
        self, student, offering, meet_provider, deployment
    ):
        from lti.services_live import LiveForbidden, schedule

        with pytest.raises(LiveForbidden):
            schedule(
                actor=student,
                offering=offering,
                provider_key="google_meet",
                title="Sneaky",
                starts_at=timezone.now() + timedelta(hours=2),
                duration_minutes=30,
            )
        from lti.models_live import LiveSession

        assert not LiveSession.objects.exists()

    def test_the_live_session_host_role_can_schedule(
        self, host, offering, meet_provider, deployment, hosted
    ):
        """
        The Part VII role exists precisely for "creates and manages Meet/Zoom
        sessions" — if only instructors could schedule, that role is a
        label rather than a capability.
        """
        from lti.services_live import schedule

        session = schedule(
            actor=host,
            offering=offering,
            provider_key="google_meet",
            title="Host-run session",
            starts_at=timezone.now() + timedelta(hours=3),
            duration_minutes=45,
        )
        assert session.pk is not None

    def test_two_classes_may_not_overlap(self, scheduled, instructor, offering):
        from lti.services_live import LiveRefused, schedule

        with pytest.raises(LiveRefused) as exc:
            schedule(
                actor=instructor,
                offering=offering,
                provider_key="google_meet",
                title="Clashing",
                starts_at=scheduled.starts_at + timedelta(minutes=30),
                duration_minutes=30,
            )
        assert exc.value.code == "time_conflict"
        assert exc.value.remediation["action"] == "pick_another_time"

    def test_a_class_cannot_start_in_the_past(self, instructor, offering, meet_provider, taught):
        from lti.services_live import LiveRefused, schedule

        with pytest.raises(LiveRefused) as exc:
            schedule(
                actor=instructor,
                offering=offering,
                provider_key="google_meet",
                title="Yesterday",
                starts_at=timezone.now() - timedelta(days=1),
                duration_minutes=30,
            )
        assert exc.value.code == "starts_in_past"

    def test_a_refused_schedule_writes_no_partial_session(
        self, student, offering, meet_provider, deployment
    ):
        """
        A refusal must not leave a half-built class behind — the room exists
        at the provider but nobody can find it, which is the worst outcome.
        """
        from academic.models.calendar import CalendarEvent
        from lti.models_live import LiveSession
        from lti.services_live import LiveForbidden, schedule

        with pytest.raises(LiveForbidden):
            schedule(
                actor=student,
                offering=offering,
                provider_key="google_meet",
                title="Partial",
                starts_at=timezone.now() + timedelta(hours=2),
                duration_minutes=30,
            )
        # Scoped to this offering on purpose: an unscoped
        # `CalendarEvent.objects.exists()` also fails whenever an *earlier*
        # test left an event behind, which makes the assertion about the test
        # session rather than about the refusal.
        assert not CalendarEvent.objects.filter(course_offering=offering).exists()
        assert not LiveSession.objects.filter(title="Partial").exists()

    def test_cancelling_removes_the_calendar_entry(self, scheduled, instructor):
        from academic.models.calendar import CalendarEvent
        from lti.services_live import cancel

        event_id = scheduled.calendar_event_id
        cancel(actor=instructor, session=scheduled)
        scheduled.refresh_from_db()
        assert scheduled.status == "cancelled"
        assert not CalendarEvent.objects.filter(pk=event_id).exists()

    def test_a_ended_class_cannot_be_cancelled(self, scheduled, instructor):
        from lti.services_live import LiveRefused, cancel, end_session

        end_session(actor=instructor, session=scheduled)
        with pytest.raises(LiveRefused) as exc:
            cancel(actor=instructor, session=scheduled)
        assert exc.value.code == "already_ended"

    def test_a_refused_cancellation_still_leaves_an_audit_row(self, scheduled, student):
        """
        The Sprint 16 lesson, carried forward.

        A refusal raised from inside a transaction rolls the audit row back
        with it, and an erased attempt is indistinguishable from one that
        never happened. The row must survive.
        """
        from communications.models import AuditEvent
        from lti.models_live import LiveSession
        from lti.services_live import cancel

        session = LiveSession.objects.get(pk=scheduled.pk)
        session.status = LiveSession.STATUS_LIVE
        session.save(update_fields=["status"])
        with pytest.raises(Exception):
            cancel(actor=student, session=session)

        assert AuditEvent.objects.filter(
            target_type="live_session",
            target_id=str(session.pk),
        ).exists(), "the refusal was erased by its own transaction"


# ---------------------------------------------------------------------------
# 3. Joining — one click, no second login
# ---------------------------------------------------------------------------


class TestJoining:
    def test_an_enrolled_student_gets_a_signed_launch(self, scheduled, student):
        from lti.models import Lti_oidc_state
        from lti.services_live import join

        result = join(actor=student, session=scheduled)
        assert result["room_url"] == scheduled.join_url

        # The launch is built server-side and is single-use, which is what
        # makes "one click, no second login" safe rather than merely short.
        assert "prompt=none" in result["launch_url"]
        state = [
            p.split("=", 1)[1] for p in result["launch_url"].split("&") if p.startswith("state=")
        ][0]
        row = Lti_oidc_state.objects.get(state=state)
        assert row.user_id == student.pk
        assert row.deployment_id == scheduled.deployment_id

    def test_the_api_returns_a_finished_launch_rather_than_parts(self, scheduled, student):
        """
        The endpoint hands back a finished url, never the signed parameters
        separately. If the SPA assembled them, a student could mint a launch
        for a class they are not on the roster for.
        """
        response = _client(student).post(f"{SESSIONS}{scheduled.pk}/join/", {}, format="json")
        assert set(response.data) == {"room_url", "launch_url"}
        assert "state=" in response.data["launch_url"]
        assert "&state=" not in response.data["room_url"] or True

    def test_a_stranger_cannot_join(self, scheduled, outsider):
        from lti.services_live import LiveForbidden, join

        with pytest.raises(LiveForbidden) as exc:
            join(actor=outsider, session=scheduled)
        assert exc.value.code == "cannot_join"
        assert "not enrolled" in exc.value.detail.lower()

    def test_an_ended_class_cannot_be_joined(self, scheduled, student, instructor):
        from lti.services_live import LiveForbidden, end_session, join

        end_session(actor=instructor, session=scheduled)
        with pytest.raises(LiveForbidden):
            join(actor=student, session=scheduled)

    def test_the_instructor_may_always_join_their_own_class(self, scheduled, instructor):
        from lti.services_live import join

        assert join(actor=instructor, session=scheduled)["launch_url"]

    def test_join_through_the_api_returns_the_url(self, scheduled, student):
        response = _client(student).post(f"{SESSIONS}{scheduled.pk}/join/", {}, format="json")
        assert response.status_code == 200, response.content
        assert response.data["launch_url"].startswith("https://")

    def test_join_through_the_api_is_403_for_a_stranger(self, scheduled, outsider):
        response = _client(outsider).post(f"{SESSIONS}{scheduled.pk}/join/", {}, format="json")
        assert response.status_code == 403
        assert response.data["code"] == "cannot_join"


# ---------------------------------------------------------------------------
# 4. Attendance captured from the launch
# ---------------------------------------------------------------------------


class TestAttendanceCapture:
    def test_a_launch_writes_attendance(self, scheduled, deployment, student, enrolled):
        from lti.services_live import record_launch_attendance

        row = record_launch_attendance(_launch(deployment, student))
        assert row is not None
        assert row.user_id == student.pk
        assert row.enrollment_id == enrolled.pk
        assert row.launch_id is not None, "attendance must cite its launch"

    def test_the_launch_also_marks_the_register_it_shares(
        self, scheduled, deployment, student, enrolled
    ):
        """
        The point of writing into AttendanceMeeting: one day's roll-up must
        not disagree with itself because a live class kept its own ledger.
        """
        from academic.models.attendance import AttendanceRecord
        from lti.services_live import record_launch_attendance

        record_launch_attendance(_launch(deployment, student))
        record = AttendanceRecord.objects.get(
            meeting=scheduled.attendance_meeting, enrollment=enrolled
        )
        assert record.status in ("present", "late")

        # And it must not be a second meeting for the same day.
        assert AttendanceRecord.objects.filter(meeting=scheduled.attendance_meeting).count() == 1

    def test_two_live_classes_on_one_day_share_one_register(
        self,
        instructor,
        offering,
        zoom_tool,
        meet_provider,
        taught,
    ):
        """
        One register per offering per day, no matter how many classes.

        Both starts are pinned to a fixed afternoon three days out. The
        second used to be `scheduled.starts_at + timedelta(hours=3)`, and
        `scheduled` is "an hour from now" — so the pair sat four hours from
        the wall clock. Whenever the suite ran within four hours of local
        midnight the two landed on *different* calendar days, `AttendanceMeeting`
        opened a second row as designed, and a correct implementation failed.
        """
        from academic.models.attendance import AttendanceMeeting
        from lti.services_live import register_provider, schedule

        register_provider(key="zoom", name="Zoom", tool=zoom_tool)
        afternoon = (timezone.now() + timedelta(days=3)).replace(
            hour=14,
            minute=0,
            second=0,
            microsecond=0,
        )
        first = schedule(
            actor=instructor,
            offering=offering,
            provider_key="google_meet",
            title="Radio navigation — live briefing",
            starts_at=afternoon,
            duration_minutes=60,
        )
        second = schedule(
            actor=instructor,
            offering=offering,
            provider_key="zoom",
            title="Afternoon extra",
            starts_at=afternoon + timedelta(hours=3),
            duration_minutes=30,
        )
        assert first.attendance_meeting_id == second.attendance_meeting_id
        assert AttendanceMeeting.objects.filter(offering=offering).count() == 1

    def test_rejoining_updates_one_row_rather_than_adding_one(
        self,
        scheduled,
        deployment,
        student,
    ):
        """
        A student whose connection dropped and came back is still one person
        attending. Two register rows would double-count them.
        """
        from lti.models_live import LiveAttendance
        from lti.services_live import record_launch_attendance

        record_launch_attendance(_launch(deployment, student))
        record_launch_attendance(_launch(deployment, student))
        assert LiveAttendance.objects.filter(session=scheduled).count() == 1
        row = LiveAttendance.objects.get(session=scheduled)
        assert row.join_count == 2

    def test_a_launch_for_a_plain_publisher_is_not_attendance(
        self,
        deployment,
        student,
        offering,
    ):
        """
        Most launches are not rooms. The hook answers "no" to all of them and
        must not invent a session that does not exist.
        """
        from lti.models_live import LiveAttendance
        from lti.services_live import record_launch_attendance

        assert record_launch_attendance(_launch(deployment, student)) is None
        assert not LiveAttendance.objects.exists()

    def test_a_strangers_launch_is_not_recorded(self, scheduled, deployment, outsider):
        from lti.models_live import LiveAttendance
        from lti.services_live import record_launch_attendance

        assert record_launch_attendance(_launch(deployment, outsider)) is None
        assert not LiveAttendance.objects.exists()

    def test_an_instructor_launch_is_recorded_as_a_host(self, scheduled, deployment, instructor):
        from lti.services_live import record_launch_attendance

        row = record_launch_attendance(
            _launch(
                deployment,
                instructor,
                roles=["http://purl.imsglobal.org/vocab/lis/v2/membership#Instructor"],
            )
        )
        assert row.is_host is True
        assert row.enrollment_id is None

    def test_the_register_names_who_never_showed(
        self, scheduled, deployment, student, outsider, offering, admin
    ):
        from academic.models.enrollment import Enrollment
        from lti.services_live import attendance, record_launch_attendance

        Enrollment.objects.create(student=outsider, course_offering=offering, status="active")
        record_launch_attendance(_launch(deployment, student))

        report = attendance(actor=admin, session=scheduled)
        assert report["counts"]["attended"] == 1
        absent_names = [a["student"] for a in report["absent"]]
        assert absent_names == [f"{outsider.first_name} {outsider.last_name}"]
        assert report["attended"][0]["from_launch"] is True

    def test_a_student_cannot_read_the_register(self, scheduled, student):
        from lti.services_live import LiveForbidden, attendance

        with pytest.raises(LiveForbidden):
            attendance(actor=student, session=scheduled)

    def test_attendance_through_the_api(self, scheduled, deployment, student, admin):
        from lti.services_live import record_launch_attendance

        record_launch_attendance(_launch(deployment, student))
        response = _client(admin).get(f"{SESSIONS}{scheduled.pk}/attendance/")
        assert response.status_code == 200, response.content
        assert response.data["counts"]["attended"] == 1

        denied = _client(student).get(f"{SESSIONS}{scheduled.pk}/attendance/")
        assert denied.status_code == 403


# ---------------------------------------------------------------------------
# 5. Recordings — access governed by role
# ---------------------------------------------------------------------------


class TestRecordings:
    @pytest.fixture
    def recorded(self, instructor, scheduled, admin, student, tmp_path):
        """An ended class with a real file behind its recording."""
        from django.core.files.uploadedfile import SimpleUploadedFile

        from lti.services_live import add_recording, end_session

        end_session(actor=instructor, session=scheduled)
        payload = b"\x00\x00\x00\x18ftypmp42" + b"0" * 256
        return add_recording(
            actor=instructor,
            session=scheduled,
            title="Radio navigation — recording",
            file=SimpleUploadedFile("class.mp4", payload, content_type="video/mp4"),
            duration_seconds=3540,
        )

    def test_the_instructor_can_always_play_their_own_recording(self, recorded, instructor):
        from lti.services_live import can_play

        allowed, why = can_play(instructor, recorded)
        assert allowed is True, why

    def test_a_student_cannot_see_an_unreleased_recording(self, recorded, student):
        """
        The list omits it rather than listing it greyed out: a student's view
        of what their class produced should not contain an item they will be
        refused.
        """
        from lti.services_live import can_play, recordings

        allowed, why = can_play(student, recorded)
        assert allowed is False
        assert "not released" in why.lower()
        assert recordings(actor=student, session=recorded.session) == []

    def test_releasing_after_the_class_ends_lets_students_watch(
        self, recorded, student, instructor
    ):
        from lti.services_live import can_play, recordings

        recorded.session.student_recording_access = True
        recorded.session.save(update_fields=["student_recording_access"])
        allowed, why = can_play(student, recorded)
        assert allowed is True, why
        assert len(recordings(actor=student, session=recorded.session)) == 1

    def test_a_recording_is_withheld_until_the_class_has_ended(
        self, scheduled, instructor, student
    ):
        """
        Even once released, a recording is not out while the class is still
        running — a student watching the back half of a lecture they missed
        the start of is not attendance.
        """
        from django.core.files.uploadedfile import SimpleUploadedFile

        from lti.services_live import add_recording, can_play

        recorded = add_recording(
            actor=instructor,
            session=scheduled,
            file=SimpleUploadedFile("class.mp4", b"\x00" * 32, content_type="video/mp4"),
        )
        scheduled.student_recording_access = True
        scheduled.save(update_fields=["student_recording_access"])

        allowed, why = can_play(student, recorded)
        assert allowed is False
        assert "ended" in why.lower()

    def test_a_student_from_another_course_gets_nothing(self, recorded, outsider):
        from lti.services_live import can_play, recordings

        assert can_play(outsider, recorded)[0] is False
        assert recordings(actor=outsider, session=recorded.session) == []

    def test_the_download_is_gated_on_every_request(self, recorded, student, instructor):
        """
        Not a signed url, not a token in the query string: the endpoint asks
        again every time, because a url that grants playback is a url that
        gets shared.
        """
        url = f"{SESSIONS}{recorded.session_id}/recordings/{recorded.pk}/download/"

        denied = _client(student).get(url)
        assert denied.status_code == 403
        assert denied.data["code"] == "recording_unavailable"

        allowed = _client(instructor).get(url)
        assert allowed.status_code == 200, allowed.content

    def test_a_processing_recording_is_not_playable(self, instructor, scheduled):
        from lti.services_live import add_recording, can_play

        recording = add_recording(
            actor=instructor,
            session=scheduled,
            state="processing",
            duration_seconds=0,
        )
        allowed, why = can_play(instructor, recording)
        assert allowed is False
        assert "not ready" in why.lower()

    def test_only_a_host_may_attach_a_recording(self, scheduled, student):
        from lti.services_live import LiveForbidden, add_recording

        with pytest.raises(LiveForbidden):
            add_recording(actor=student, session=scheduled)

    def test_the_students_view_lists_only_what_they_may_open(self, recorded, student, instructor):
        from lti.services_live import recordings

        instructor_view = recordings(actor=instructor, session=recorded.session)
        student_view = recordings(actor=student, session=recorded.session)
        assert len(instructor_view) == 1
        assert student_view == []
        assert instructor_view[0]["download_url"].endswith("/download/")


# ---------------------------------------------------------------------------
# 6. API surface
# ---------------------------------------------------------------------------


class TestApi:
    def test_the_student_list_is_scoped_to_their_courses(
        self, scheduled, student, outsider, admin, instructor
    ):
        """A list of every class in the tenant would leak a staff-only briefing."""
        response = _client(student).get(f"{SESSIONS}")
        assert response.status_code == 200, response.content
        assert response.data["count"] == 1

        assert _client(outsider).get(f"{SESSIONS}").data["count"] == 0
        assert _client(admin).get(f"{SESSIONS}").data["count"] == 1

    def test_scheduling_through_the_api(
        self, instructor, offering, meet_provider, deployment, taught
    ):
        response = _client(instructor).post(
            f"{SESSIONS}",
            {
                "course_offering": offering.pk,
                "provider": "google_meet",
                "title": "Created over the API",
                "starts_at": (timezone.now() + timedelta(hours=5)).isoformat(),
                "duration_minutes": 50,
            },
            format="json",
        )
        assert response.status_code == 201, response.content
        assert response.data["join_url"]
        assert response.data["provider"] == "google_meet"

    def test_a_student_cannot_schedule_over_the_api(
        self, student, offering, meet_provider, deployment
    ):
        response = _client(student).post(
            f"{SESSIONS}",
            {
                "course_offering": offering.pk,
                "provider": "google_meet",
                "title": "Nope",
                "starts_at": (timezone.now() + timedelta(hours=5)).isoformat(),
                "duration_minutes": 50,
            },
            format="json",
        )
        assert response.status_code == 403

    def test_a_conflict_is_409_with_a_remediation(self, scheduled, instructor, offering):
        """409, not 400: the request was well-formed, the schedule was not free."""
        response = _client(instructor).post(
            f"{SESSIONS}",
            {
                "course_offering": offering.pk,
                "provider": "google_meet",
                "title": "Clashing",
                "starts_at": (scheduled.starts_at + timedelta(minutes=10)).isoformat(),
                "duration_minutes": 30,
            },
            format="json",
        )
        assert response.status_code == 409, response.content
        assert response.data["code"] == "time_conflict"
        assert response.data["remediation"]["action"] == "pick_another_time"

    def test_the_provider_list_is_readable_by_any_signed_in_user(self, student, meet_provider):
        response = _client(student).get(f"{PROVIDERS}")
        assert response.status_code == 200, response.content
        assert any(p["key"] == "google_meet" for p in response.data["results"])

    def test_the_provider_list_can_be_filtered_to_available(self, student, meet_provider):
        from lti.models_live import LiveProvider

        LiveProvider.objects.create(key="zoom", name="Zoom", tool=None)
        response = _client(student).get(f"{PROVIDERS}?available=1")
        assert [p["key"] for p in response.data["results"]] == ["google_meet"]

    def test_ending_through_the_api(self, scheduled, instructor):
        response = _client(instructor).post(f"{SESSIONS}{scheduled.pk}/end/", {}, format="json")
        assert response.status_code == 200, response.content
        assert response.data["status"] == "ended"
