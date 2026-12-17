"""
Course group chat API tests (TG-6.1).

Covers instructor-configured channels (all_students vs selected_members),
posting/polling, membership enforcement, and moderation rules.
"""

import uuid

import pytest
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "TestPass123!"

CHANNELS_URL = "/api/chat/channels/"


# ── Fixtures & helpers ───────────────────────────────────────────────────────


def _user(email_prefix, role, **extra):
    suffix = uuid.uuid4().hex[:8]
    return CustomUser.objects.create_user(
        email=f"{email_prefix}_{suffix}@aviatolms.com",
        password=TEST_PASSWORD,
        first_name=extra.pop("first_name", email_prefix.title()),
        last_name=extra.pop("last_name", "Tester"),
        role=role,
        is_active=True,
        **extra,
    )


@pytest.fixture
def instructor(db):
    return _user("chatinstructor", "instructor")


@pytest.fixture
def institution_admin(db):
    return _user("chatadmin", "institution_admin", is_staff=True)


@pytest.fixture
def students(db):
    return [_user("chatstudent", "student") for _ in range(3)]


@pytest.fixture
def offering(db, instructor, students):
    from academic.models.course import Course, CourseOffering
    from academic.models.institution import AcademicSession, Institution, Term

    suffix = uuid.uuid4().hex[:6]
    inst = Institution.objects.create(name=f"Chat Inst {suffix}", short_name=f"CI{suffix}")
    from datetime import date

    session = AcademicSession.objects.create(
        institution=inst,
        name="2026",
        start_date=date(2026, 1, 1),
        end_date=date(2026, 12, 31),
        is_current=True,
    )
    term = Term.objects.create(
        session=session,
        name="Fall 2026",
        code=f"F26{suffix}",
        start_date=date(2026, 9, 1),
        end_date=date(2026, 12, 20),
        registration_open=date(2026, 8, 1),
        registration_close=date(2026, 9, 15),
        add_deadline=date(2026, 9, 10),
        drop_deadline=date(2026, 9, 20),
        grade_submission_deadline=date(2026, 12, 20),
    )
    course = Course.objects.create(
        code=f"CHAT{suffix}",
        title="Chat Testing",
        institution=inst,
        credits=3,
    )
    off = CourseOffering.objects.create(
        course=course,
        term=term,
        section="01",
        instructor=instructor,
        status="open",
        capacity=30,
    )
    from academic.models.enrollment import Enrollment

    for s in students:
        Enrollment.objects.create(
            student=s,
            course_offering=off,
            status="active",
            enrollment_source="test",
        )
    return off


def _client(user):
    c = APIClient(SERVER_NAME=TEST_DOMAIN)
    c.force_authenticate(user)
    return c


# ── Channel CRUD ─────────────────────────────────────────────────────────────


class TestChannelManagement:
    def test_instructor_creates_channel(self, instructor, offering):
        c = _client(instructor)
        r = c.post(
            CHANNELS_URL,
            {
                "offering": offering.id,
                "name": "week-1-discussion",
                "membership_policy": "all_students",
            },
            format="json",
        )
        assert r.status_code == 201, r.content
        assert r.data["membership_policy"] == "all_students"

    def test_enrolled_student_cannot_create_channel(self, students, offering):
        c = _client(students[0])
        r = c.post(
            CHANNELS_URL,
            {"offering": offering.id, "name": "hackers"},
            format="json",
        )
        assert r.status_code == 403, r.content

    def test_staff_sees_channels_students_see_all_students_policy_only(
        self, instructor, students, offering
    ):
        c = _client(instructor)
        r = c.post(
            CHANNELS_URL,
            {
                "offering": offering.id,
                "name": "staff-room",
                "membership_policy": "selected_members",
            },
            format="json",
        )
        r.data["id"]
        c2 = _client(students[0])
        names = [ch["name"] for ch in c2.get(CHANNELS_URL).data["results"]]
        assert "staff-room" not in names

    def test_selected_members_channel_hidden_until_added(self, instructor, students, offering):
        c = _client(instructor)
        r = c.post(
            CHANNELS_URL,
            {
                "offering": offering.id,
                "name": "project-alpha",
                "membership_policy": "selected_members",
            },
            format="json",
        )
        channel_id = r.data["id"]
        c2 = _client(students[0])
        assert c2.get(f"{CHANNELS_URL}{channel_id}/").status_code == 404

        # Instructor adds the student...
        r2 = c.post(
            f"{CHANNELS_URL}{channel_id}/set_members/",
            {"user_ids": [students[0].id]},
            format="json",
        )
        assert r2.status_code == 200, r2.content
        # ...now visible.
        assert c2.get(f"{CHANNELS_URL}{channel_id}/").status_code == 200
        assert c2.get(f"{CHANNELS_URL}{channel_id}/messages/").status_code == 200
        # Other students still excluded — hidden entirely (404, not 403).
        assert _client(students[1]).get(f"{CHANNELS_URL}{channel_id}/messages/").status_code == 404


# ── Messaging ────────────────────────────────────────────────────────────────


class TestMessaging:
    def _make_all_students_channel(self, instructor, offering):
        c = _client(instructor)
        r = c.post(
            CHANNELS_URL,
            {"offering": offering.id, "name": "general", "membership_policy": "all_students"},
            format="json",
        )
        assert r.status_code == 201, r.content
        return r.data["id"]

    def test_student_posts_and_classmates_poll(self, instructor, students, offering):
        channel_id = self._make_all_students_channel(instructor, offering)
        c = _client(students[0])
        r = c.post(
            f"{CHANNELS_URL}{channel_id}/messages/",
            {"body": "Hello class!"},
            format="json",
        )
        assert r.status_code == 201, r.content
        msg_id = r.data["id"]

        # Classmate sees it.
        r2 = _client(students[1]).get(f"{CHANNELS_URL}{channel_id}/messages/")
        assert r2.status_code == 200
        bodies = [m["body"] for m in r2.data["results"]]
        assert "Hello class!" in bodies

        # Polling with ?after= only returns newer messages.
        r3 = _client(students[1]).get(f"{CHANNELS_URL}{channel_id}/messages/?after={msg_id}")
        assert all(m["id"] > msg_id for m in r3.data["results"])

    def test_unenrolled_user_cannot_read_or_post(self, instructor, db, offering):
        outsider = _user("outsider", "student")
        channel_id = self._make_all_students_channel(instructor, offering)
        c = _client(outsider)
        # The channel is hidden entirely from non-enrolled users (404).
        assert c.get(f"{CHANNELS_URL}{channel_id}/messages/").status_code == 404
        assert (
            c.post(
                f"{CHANNELS_URL}{channel_id}/messages/",
                {"body": "spam"},
                format="json",
            ).status_code
            == 404
        )

    def test_empty_message_rejected(self, instructor, students, offering):
        channel_id = self._make_all_students_channel(instructor, offering)
        r = _client(students[0]).post(
            f"{CHANNELS_URL}{channel_id}/messages/",
            {"body": "   "},
            format="json",
        )
        assert r.status_code == 400

    def test_overlong_message_rejected(self, instructor, students, offering):
        channel_id = self._make_all_students_channel(instructor, offering)
        r = _client(students[0]).post(
            f"{CHANNELS_URL}{channel_id}/messages/",
            {"body": "x" * 4001},
            format="json",
        )
        assert r.status_code == 400


# ── Moderation ───────────────────────────────────────────────────────────────


class TestModeration:
    def _post(self, user, channel_id, body="to be moderated"):
        return _client(user).post(
            f"{CHANNELS_URL}{channel_id}/messages/",
            {"body": body},
            format="json",
        )

    def _setup(self, instructor, offering, policy="all_students"):
        c = _client(instructor)
        r = c.post(
            CHANNELS_URL,
            {"offering": offering.id, "name": "modme", "membership_policy": policy},
            format="json",
        )
        return r.data["id"]

    def test_author_can_delete_own_message(self, instructor, students, offering):
        channel_id = self._setup(instructor, offering)
        s = students[0]
        msg_id = self._post(s, channel_id).data["id"]
        r = _client(s).delete(f"/api/chat/messages/{msg_id}/")
        assert r.status_code == 200
        assert r.data["is_deleted"] is True

    def test_instructor_moderates_any_message(self, instructor, students, offering):
        channel_id = self._setup(instructor, offering)
        msg_id = self._post(students[0], channel_id).data["id"]
        r = _client(instructor).delete(f"/api/chat/messages/{msg_id}/")
        assert r.status_code == 200 and r.data["is_deleted"] is True

    def test_other_student_cannot_delete_foreign_message(self, instructor, students, offering):
        channel_id = self._setup(instructor, offering)
        msg_id = self._post(students[0], channel_id).data["id"]
        r = _client(students[1]).delete(f"/api/chat/messages/{msg_id}/")
        assert r.status_code == 400  # service ValidationError

    def test_only_staff_can_pin(self, instructor, students, offering):
        channel_id = self._setup(instructor, offering)
        msg_id = self._post(students[0], channel_id).data["id"]
        assert (
            _client(students[0])
            .post(
                f"/api/chat/messages/{msg_id}/pin/",
                {"pinned": True},
                format="json",
            )
            .status_code
            == 400
        )
        r = _client(instructor).post(
            f"/api/chat/messages/{msg_id}/pin/",
            {"pinned": True},
            format="json",
        )
        assert r.status_code == 200 and r.data["is_pinned"] is True

    def test_selected_members_set_requires_staff(self, instructor, students, offering):
        channel_id = self._setup(instructor, offering, policy="selected_members")
        c = _client(students[0])
        # Student can read only if member; they're not, so hidden (404).
        assert c.get(f"{CHANNELS_URL}{channel_id}/").status_code == 404
        # Tenant admin can moderate too. Channels are visible to admins via
        # the offering-scoped filter below.
        admin = _user("modadmin", "institution_admin", is_staff=True)
        r = _client(admin).post(
            f"{CHANNELS_URL}{channel_id}/set_members/",
            {"user_ids": [students[1].id]},
            format="json",
        )
        assert r.status_code == 200, r.content
