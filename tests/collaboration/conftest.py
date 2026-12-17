"""
Shared fixtures for the Sprint 19 collaboration tests.

Two things every module here needs and should not rebuild: a *scheduled
tenant* to hang schedule rows off, and a guarantee that rows left by a
previous module (or by the demo seed) cannot leak in. The second is why the
autouse cleanup exists at all — the demo tenant writes real conversations,
subscriptions and devices into this schema, and a test that counts posts then
counts the demo's.
"""

import datetime
import uuid

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "AviationTest123!"


@pytest.fixture(autouse=True)
def clean_collaboration():
    """
    Remove Sprint 19 rows before each test.

    Deletion order follows the foreign keys: deliveries hang off devices,
    mentions off posts, revisions and participants off conversations. The
    calendar's other sources (bookings, live sessions) are cleaned by the
    modules that create them, since other suites own those tables.
    """
    from ai.models import FeatureFlag
    from collaboration.models import (
        CalendarSubscription,
        Conversation,
        ConversationParticipant,
        Mention,
        NotificationPreference,
        Post,
        PushDelivery,
        PushDevice,
        WikiRevision,
    )

    # Flag rows too: they are global, and the demo seed enables some of them,
    # so a "flag is off" test would inherit the demo's setting.
    FeatureFlag.objects.filter(
        key__in=[
            "calendar.unified",
            "communications.suite",
            "notifications.push",
            "agent.conversational_tools",
        ],
    ).delete()

    for model in (
        PushDelivery,
        PushDevice,
        NotificationPreference,
        Mention,
        Post,
        WikiRevision,
        ConversationParticipant,
        Conversation,
        CalendarSubscription,
    ):
        model.objects.all().delete()
    yield


# ── Users ───────────────────────────────────────────────────────────────────


def make_user(prefix, role, **extra):
    from accounts.models.custom_user import CustomUser

    return CustomUser.objects.create_user(
        email=f"{prefix}_{uuid.uuid4().hex[:8]}@aviatolms.com",
        password=TEST_PASSWORD,
        first_name=extra.pop("first_name", prefix.title()),
        last_name=extra.pop("last_name", "Tester"),
        role=role,
        is_active=True,
        **extra,
    )


@pytest.fixture
def instructor():
    return make_user("instructor", "instructor")


@pytest.fixture
def student():
    return make_user("student", "student")


@pytest.fixture
def other_student():
    return make_user("otherstudent", "student")


@pytest.fixture
def institution_admin():
    return make_user("tenantadmin", "institution_admin")


# ── Academic spine ──────────────────────────────────────────────────────────


@pytest.fixture
def institution():
    from academic.models.institution import Institution

    return Institution.objects.create(
        name=f"S19 College {uuid.uuid4().hex[:6]}",
        short_name=f"S19{uuid.uuid4().hex[:4].upper()}",
    )


@pytest.fixture
def session(institution):
    from academic.models.institution import AcademicSession

    today = timezone.localdate()
    return AcademicSession.objects.create(
        institution=institution,
        name="Academic Year 2026-27",
        code=f"AY{uuid.uuid4().hex[:4].upper()}",
        start_date=today - datetime.timedelta(days=30),
        end_date=today + datetime.timedelta(days=300),
        is_current=True,
    )


@pytest.fixture
def term(institution, session):
    """A term spanning today−7 to today+60, so both past and future matter."""
    from academic.models.institution import Term

    today = timezone.localdate()
    return Term.objects.create(
        session=session,
        name="S19 Term",
        code=f"S19T{uuid.uuid4().hex[:4].upper()}",
        start_date=today - datetime.timedelta(days=7),
        end_date=today + datetime.timedelta(days=60),
        registration_open=today - datetime.timedelta(days=7),
        registration_close=today + datetime.timedelta(days=30),
        add_deadline=today + datetime.timedelta(days=3),
        drop_deadline=today + datetime.timedelta(days=20),
        grade_submission_deadline=today + datetime.timedelta(days=55),
    )


@pytest.fixture
def course(institution):
    from academic.models.course import Course

    return Course.objects.create(
        code=f"S19C{uuid.uuid4().hex[:4].upper()}",
        title="Principles of Flight",
        institution=institution,
        credits=10,
    )


@pytest.fixture
def offering(course, term, instructor):
    """
    An offering with a published timetable (Mondays and Wednesdays, 09:00).

    ``schedule_days`` is what the ``schedule`` calendar source expands, so a
    test that wants that source needs it set.
    """
    from academic.models.course import CourseOffering

    return CourseOffering.objects.create(
        course=course,
        term=term,
        section="A",
        instructor=instructor,
        status="published",
        schedule_days="Mon, Wed",
        schedule_start_time=datetime.time(9, 0),
        schedule_end_time=datetime.time(10, 30),
        location="Room 1",
    )


@pytest.fixture
def enrolled(student, offering):
    from academic.models.enrollment import Enrollment

    return Enrollment.objects.create(
        student=student,
        course_offering=offering,
        status="active",
    )


# ── Schedule rows from other sprints' tables ────────────────────────────────


@pytest.fixture
def flight_booking(student, offering, institution):
    """A flight booking for the student, tomorrow 14:00–16:00."""
    from aviation.models import ResourceBooking

    start = timezone.now() + datetime.timedelta(days=1)
    start = start.replace(hour=14, minute=0, second=0, microsecond=0)
    return ResourceBooking.objects.create(
        institution=institution,
        booking_type="flight",
        student=student,
        instructor=None,
        start_at=start,
        end_at=start + datetime.timedelta(hours=2),
        purpose="Navigation",
        status="scheduled",
    )


@pytest.fixture
def classroom_booking(offering, instructor, institution):
    from operations.classroom_models import Classroom, ClassroomBooking

    room = Classroom.objects.create(
        institution=institution,
        code=f"S19-{uuid.uuid4().hex[:4].upper()}",
        name="Sim Lab",
        room_type="physical",
        location="Campus",
        capacity=30,
    )
    start = timezone.now() + datetime.timedelta(days=1)
    start = start.replace(hour=9, minute=0, second=0, microsecond=0)
    return ClassroomBooking.objects.create(
        classroom=room,
        title="Systems lecture",
        session_type="class",
        start_at=start,
        end_at=start + datetime.timedelta(hours=2),
        course_offering=offering,
        instructor=instructor,
        status="confirmed",
    )


@pytest.fixture
def live_session(offering, instructor):
    from lti.models_live import LiveProvider, LiveSession

    # ``key`` is globally unique and the demo seed already registers Zoom, so
    # reuse whatever is there rather than colliding with it.
    provider, _ = LiveProvider.objects.get_or_create(
        key="zoom",
        defaults={"name": "Zoom"},
    )
    start = timezone.now() + datetime.timedelta(days=2)
    start = start.replace(hour=11, minute=0, second=0, microsecond=0)
    return LiveSession.objects.create(
        course_offering=offering,
        provider=provider,
        title="Live briefing",
        starts_at=start,
        ends_at=start + datetime.timedelta(hours=1),
        status=LiveSession.STATUS_SCHEDULED,
        join_url="https://zoom.us/j/123456",
        created_by=instructor,
    )


# ── Feature flags ───────────────────────────────────────────────────────────


@pytest.fixture
def enable_flags():
    """
    Switch Sprint 19's feature flags on or off by short name.

    ``enable_flags(calendar=True, conversations=True)``. Only the flags named
    are touched, so a test can leave the rest dark — which is what makes the
    "flag off" half of the Definition of Done testable rather than asserted.
    """
    from ai.models import FeatureFlag
    from collaboration.permissions import (
        FLAG_AGENT_TOOLS,
        FLAG_CALENDAR,
        FLAG_CONVERSATIONS,
        FLAG_PUSH,
    )

    keys = {
        "calendar": FLAG_CALENDAR,
        "conversations": FLAG_CONVERSATIONS,
        "push": FLAG_PUSH,
        "agent_tools": FLAG_AGENT_TOOLS,
    }

    def _set(**names):
        unknown = set(names) - set(keys)
        if unknown:
            raise AssertionError(f"Unknown flag name(s): {sorted(unknown)}")
        for name, enabled in names.items():
            FeatureFlag.objects.update_or_create(
                key=keys[name],
                scope="global",
                defaults={
                    "enabled": bool(enabled),
                    "rollout_percentage": 100,
                    "roles": [],
                },
            )
        return {name: bool(v) for name, v in names.items()}

    return _set


@pytest.fixture
def api_client():
    def _make(user):
        c = APIClient(SERVER_NAME=TEST_DOMAIN)
        c.force_authenticate(user)
        return c

    return _make
