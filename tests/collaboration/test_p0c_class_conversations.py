"""
P0c — Class Conversations on assignments/tests (Blackboard parity).

One thread anchored to an assignment or a test, gated by the instructor's
``class_conversations_enabled`` toggle, mutually exclusive with blind /
anonymous grading. Enrolled students and offering staff read and post;
staff moderate (lock, delete posts).
"""
import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from academic.models import (
    AcademicSession, Assignment, Course, CourseOffering, Department,
    Enrollment, Institution, Term,
)
from assessment.models import Assessment
from collaboration.models import Conversation

pytestmark = pytest.mark.django_db

TEST_DOMAIN = "test.localhost"
CONVERSATIONS_URL = "/api/collaboration/conversations/"


@pytest.fixture(autouse=True)
def enable_conversations_flag():
    from ai.models import FeatureFlag
    from collaboration.permissions import FLAG_CONVERSATIONS
    FeatureFlag.objects.update_or_create(
        key=FLAG_CONVERSATIONS,
        scope="global",
        defaults={"enabled": True, "rollout_percentage": 100, "roles": []},
    )


@pytest.fixture
def offering(db):
    inst = Institution.objects.create(name="Test Institution", short_name="TI")
    dept = Department.objects.create(name="Aviation", code="AVN", institution=inst)
    session = AcademicSession.objects.create(
        institution=inst, name="2026-2027", code="AY26",
        start_date="2026-09-01", end_date="2027-06-15",
    )
    now = timezone.now().date()
    term = Term.objects.create(
        session=session, name="Fall 2026", code="F26",
        start_date=now, end_date=now + timezone.timedelta(days=120),
        registration_open=now - timezone.timedelta(days=30),
        registration_close=now + timezone.timedelta(days=30),
        add_deadline=now + timezone.timedelta(days=14),
        drop_deadline=now + timezone.timedelta(days=30),
        grade_submission_deadline=now + timezone.timedelta(days=135),
    )
    course = Course.objects.create(
        institution=inst, department=dept,
        code="AVN101", title="Aviation Fundamentals", credits=3,
        level="undergraduate",
    )
    return CourseOffering.objects.create(
        course=course, term=term, section="A1", capacity=30, status="open",
    )


def _user(email, role):
    from django.contrib.auth import get_user_model
    return get_user_model().objects.create(
        email=email, first_name="T", last_name=role.title(),
        role=role, is_active=True,
    )


@pytest.fixture
def instructor(offering):
    user = _user("instructor@test.com", "instructor")
    offering.instructor = user
    offering.save()
    return user


@pytest.fixture
def student(offering):
    user = _user("student@test.com", "student")
    Enrollment.objects.create(
        student=user, course_offering=offering,
        status="active", enrollment_source="test",
    )
    return user


@pytest.fixture
def outsider(db):
    return _user("outsider@test.com", "student")


@pytest.fixture
def assignment(offering):
    return Assignment.objects.create(
        offering=offering, title="Essay 1", class_conversations_enabled=True,
    )


@pytest.fixture
def assessment(offering):
    return Assessment.objects.create(
        course_offering=offering, title="Quiz 1", status="published",
        class_conversations_enabled=True,
    )


def _client(user):
    c = APIClient(SERVER_NAME=TEST_DOMAIN)
    c.force_authenticate(user=user)
    return c


class TestAnchorCreation:
    def test_for_assignment_get_or_create(self, assignment, student, instructor):
        first = _client(student).post(
            f"{CONVERSATIONS_URL}for_assignment/",
            {"assignment_id": assignment.id}, format="json",
        )
        assert first.status_code == 201, first.content
        assert first.data["kind"] == "class_conversation"
        assert first.data["assignment"] == assignment.id
        assert first.data["assessment"] is None
        assert first.data["course_offering"] == assignment.offering_id

        # Second caller (the instructor) gets the same thread, not a new one.
        second = _client(instructor).post(
            f"{CONVERSATIONS_URL}for_assignment/",
            {"assignment_id": assignment.id}, format="json",
        )
        assert second.status_code == 200, second.content
        assert second.data["id"] == first.data["id"]
        assert Conversation.objects.filter(assignment=assignment).count() == 1

    def test_for_assessment_get_or_create(self, assessment, student):
        resp = _client(student).post(
            f"{CONVERSATIONS_URL}for_assessment/",
            {"assessment_id": assessment.id}, format="json",
        )
        assert resp.status_code == 201, resp.content
        assert resp.data["assessment"] == assessment.id
        assert resp.data["assignment"] is None
        again = _client(student).post(
            f"{CONVERSATIONS_URL}for_assessment/",
            {"assessment_id": assessment.id}, format="json",
        )
        assert again.status_code == 200
        assert again.data["id"] == resp.data["id"]

    def test_missing_and_unknown_anchor(self, student):
        c = _client(student)
        assert c.post(
            f"{CONVERSATIONS_URL}for_assignment/", {}, format="json",
        ).status_code == 400
        assert c.post(
            f"{CONVERSATIONS_URL}for_assignment/",
            {"assignment_id": 999999}, format="json",
        ).status_code == 404

    def test_generic_create_rejects_two_anchors(
        self, assignment, assessment, instructor,
    ):
        resp = _client(instructor).post(
            CONVERSATIONS_URL,
            {
                "kind": "class_conversation",
                "title": "Both anchors",
                "course_offering": assignment.offering_id,
                "assignment_id": assignment.id,
                "assessment_id": assessment.id,
            },
            format="json",
        )
        assert resp.status_code == 403


class TestToggleOffDenial:
    def test_assignment_toggle_off(self, offering, student):
        plain = Assignment.objects.create(offering=offering, title="No thread")
        resp = _client(student).post(
            f"{CONVERSATIONS_URL}for_assignment/",
            {"assignment_id": plain.id}, format="json",
        )
        assert resp.status_code == 403
        assert "not enabled" in resp.data["detail"]
        assert not Conversation.objects.filter(assignment=plain).exists()

    def test_assessment_toggle_off(self, offering, student):
        plain = Assessment.objects.create(
            course_offering=offering, title="No thread", status="published",
        )
        resp = _client(student).post(
            f"{CONVERSATIONS_URL}for_assessment/",
            {"assessment_id": plain.id}, format="json",
        )
        assert resp.status_code == 403
        assert "not enabled" in resp.data["detail"]


class TestMutualExclusion:
    """Both directions, both models, through the PATCH surface."""

    def test_assignment_enable_conversations_while_blind(
        self, offering, instructor,
    ):
        blind = Assignment.objects.create(
            offering=offering, title="Blind", blind_marking=True,
        )
        resp = _client(instructor).patch(
            f"/api/assignments/{blind.id}/",
            {"class_conversations_enabled": True}, format="json",
        )
        assert resp.status_code == 400, resp.content
        blind.refresh_from_db()
        assert blind.class_conversations_enabled is False

    def test_assignment_enable_blind_while_conversations_on(
        self, assignment, instructor,
    ):
        resp = _client(instructor).patch(
            f"/api/assignments/{assignment.id}/",
            {"blind_marking": True}, format="json",
        )
        assert resp.status_code == 400, resp.content
        assignment.refresh_from_db()
        assert assignment.blind_marking is False

    def test_assignment_toggle_patch_round_trip(self, offering, instructor):
        plain = Assignment.objects.create(offering=offering, title="Plain")
        resp = _client(instructor).patch(
            f"/api/assignments/{plain.id}/",
            {"class_conversations_enabled": True}, format="json",
        )
        assert resp.status_code == 200, resp.content
        assert resp.data["class_conversations_enabled"] is True

    def test_assessment_enable_conversations_while_anonymous(
        self, offering, instructor,
    ):
        anon = Assessment.objects.create(
            course_offering=offering, title="Anon", anonymous_grading="blind",
        )
        resp = _client(instructor).patch(
            f"/api/assessments/{anon.id}/",
            {"class_conversations_enabled": True}, format="json",
        )
        assert resp.status_code == 400, resp.content
        anon.refresh_from_db()
        assert anon.class_conversations_enabled is False

    def test_assessment_enable_anonymous_while_conversations_on(
        self, assessment, instructor,
    ):
        resp = _client(instructor).patch(
            f"/api/assessments/{assessment.id}/",
            {"anonymous_grading": "double"}, format="json",
        )
        assert resp.status_code == 400, resp.content
        assessment.refresh_from_db()
        assert assessment.anonymous_grading == "none"

    def test_assessment_toggle_patch_round_trip(self, offering, instructor):
        plain = Assessment.objects.create(
            course_offering=offering, title="Plain",
        )
        resp = _client(instructor).patch(
            f"/api/assessments/{plain.id}/",
            {"class_conversations_enabled": True}, format="json",
        )
        assert resp.status_code == 200, resp.content
        assert resp.data["class_conversations_enabled"] is True


class TestPostingAndAccess:
    def _thread(self, assignment, user):
        resp = _client(user).post(
            f"{CONVERSATIONS_URL}for_assignment/",
            {"assignment_id": assignment.id}, format="json",
        )
        assert resp.status_code in (200, 201), resp.content
        return resp.data["id"]

    def test_student_posts_and_instructor_reads(
        self, assignment, student, instructor,
    ):
        conv_id = self._thread(assignment, student)
        posted = _client(student).post(
            f"{CONVERSATIONS_URL}{conv_id}/posts/",
            {"body": "Is the word count strict?"}, format="json",
        )
        assert posted.status_code == 201, posted.content
        posts = _client(instructor).get(f"{CONVERSATIONS_URL}{conv_id}/posts/")
        assert posts.status_code == 200
        assert any("word count" in p["body"] for p in posts.data)

    def test_non_enrolled_denied(self, assignment, outsider):
        resp = _client(outsider).post(
            f"{CONVERSATIONS_URL}for_assignment/",
            {"assignment_id": assignment.id}, format="json",
        )
        assert resp.status_code == 403
        assert not Conversation.objects.filter(assignment=assignment).exists()

    def test_non_enrolled_cannot_read_thread(
        self, assignment, student, outsider,
    ):
        conv_id = self._thread(assignment, student)
        resp = _client(outsider).get(f"{CONVERSATIONS_URL}{conv_id}/posts/")
        assert resp.status_code == 404


class TestModeration:
    def test_instructor_locks_and_deletes_student_post(
        self, assignment, student, instructor,
    ):
        conv_id = _client(student).post(
            f"{CONVERSATIONS_URL}for_assignment/",
            {"assignment_id": assignment.id}, format="json",
        ).data["id"]
        post_id = _client(student).post(
            f"{CONVERSATIONS_URL}{conv_id}/posts/",
            {"body": "Spam"}, format="json",
        ).data["id"]

        # The student opened the thread but cannot lock it: moderation is
        # staff-only for class conversations.
        denied = _client(student).post(
            f"{CONVERSATIONS_URL}{conv_id}/lock/", {}, format="json",
        )
        assert denied.status_code == 403

        deleted = _client(instructor).post(
            f"/api/collaboration/posts/{post_id}/delete/", {}, format="json",
        )
        assert deleted.status_code == 200, deleted.content
        assert deleted.data["is_deleted"] is True
        student_posts = _client(student).get(
            f"{CONVERSATIONS_URL}{conv_id}/posts/",
        )
        assert all(p["id"] != post_id for p in student_posts.data)

        locked = _client(instructor).post(
            f"{CONVERSATIONS_URL}{conv_id}/lock/", {}, format="json",
        )
        assert locked.status_code == 200, locked.content
        assert locked.data["is_locked"] is True

        refused = _client(student).post(
            f"{CONVERSATIONS_URL}{conv_id}/posts/",
            {"body": "Too late"}, format="json",
        )
        assert refused.status_code == 409

        unlocked = _client(instructor).post(
            f"{CONVERSATIONS_URL}{conv_id}/unlock/", {}, format="json",
        )
        assert unlocked.status_code == 200
        assert unlocked.data["is_locked"] is False
