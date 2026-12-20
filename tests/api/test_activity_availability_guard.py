"""Focused tests: activity endpoints respect conditional availability."""
import uuid
from datetime import date, timedelta

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "AvailGuard123!"
ASSIGNMENTS_URL = "/api/assignments/"
LESSONS_URL = "/api/lessons/"


def _user(prefix, role, **extra):
    suffix = uuid.uuid4().hex[:8]
    return CustomUser.objects.create_user(
        email=f"{prefix}_{suffix}@aviatolms.com",
        password=TEST_PASSWORD,
        first_name=prefix.title(),
        last_name="Tester",
        role=role,
        is_active=True,
        **extra,
    )


def _client(user):
    client = APIClient(SERVER_NAME=TEST_DOMAIN)
    client.force_authenticate(user)
    return client


@pytest.fixture
def student(db):
    return _user("agstudent", "student")


@pytest.fixture
def instructor(db):
    return _user("aginstructor", "instructor")


@pytest.fixture
def setup(db, instructor, student):
    from academic.models import (
        AcademicSession,
        Course,
        CourseOffering,
        Enrollment,
        Institution,
        Term,
    )
    suffix = uuid.uuid4().hex[:6]
    inst = Institution.objects.create(
        name=f"AG Inst {suffix}", short_name=f"AG{suffix}",
    )
    session = AcademicSession.objects.create(
        institution=inst, name="2026", start_date=date(2026, 1, 1),
        end_date=date(2026, 12, 31), is_current=True,
    )
    term = Term.objects.create(
        session=session, name="Fall 2026", code=f"AG{suffix}",
        start_date=date(2026, 9, 1), end_date=date(2026, 12, 20),
        registration_open=date(2026, 8, 1), registration_close=date(2026, 9, 15),
        add_deadline=date(2026, 9, 10), drop_deadline=date(2026, 9, 20),
        grade_submission_deadline=date(2026, 12, 20),
    )
    course = Course.objects.create(
        institution=inst, code=f"AGC{suffix}", title="AG Course", credits=3,
    )
    offering = CourseOffering.objects.create(
        course=course, term=term, section="01",
        instructor=instructor, status="open",
    )
    enrollment = Enrollment.objects.create(
        student=student, course_offering=offering, status="active",
    )
    return {
        "course": course, "offering": offering, "enrollment": enrollment,
        "student": student, "instructor": instructor,
    }


def _assignment(client, offering, **extra):
    payload = {"offering": offering.id, "title": extra.pop("title", "Essay"), **extra}
    r = client.post(ASSIGNMENTS_URL, payload, format="json")
    assert r.status_code == 201, r.content
    return r.data


def _lesson(client, offering, **extra):
    payload = {"offering": offering.id, "title": extra.pop("title", "Lesson"), **extra}
    r = client.post(LESSONS_URL, payload, format="json")
    assert r.status_code == 201, r.content
    lesson = r.data
    page = client.post(
        "/api/lesson-pages/", {"lesson": lesson["id"], "title": "Page 1", "order": 1},
        format="json",
    )
    assert page.status_code == 201, page.content
    r = client.post(f"{LESSONS_URL}{lesson['id']}/publish/", {}, format="json")
    assert r.status_code == 200, r.content
    return lesson


class TestAssignmentAvailabilityGuard:
    def test_locked_assignment_blocks_submission(self, setup):
        from academic.models import (
            Activity,
            AssignmentSubmission,
            AvailabilityNode,
        )
        c = _client(setup["instructor"])
        data = _assignment(c, setup["offering"])
        activity = Activity.objects.get(assignment_id=data["id"])
        node = AvailabilityNode.objects.create(
            owner_type="activity", owner_id=activity.id,
            condition_type="date",
            params={"release_at": (timezone.now() + timedelta(days=10)).isoformat()},
            order=0,
        )

        s = _client(setup["student"])
        r = s.post(
            f"{ASSIGNMENTS_URL}{data['id']}/submit/",
            {"text_content": "Locked work"}, format="json",
        )
        assert r.status_code == 403, r.content
        assert "Not available yet." in str(r.data["detail"])
        assert not AssignmentSubmission.objects.filter(
            assignment_id=data["id"], student=setup["student"],
        ).exists()

        # Release the activity: the same submission now passes.
        node.params = {
            "release_at": (timezone.now() - timedelta(days=1)).isoformat(),
        }
        node.save()
        r = s.post(
            f"{ASSIGNMENTS_URL}{data['id']}/submit/",
            {"text_content": "Open work"}, format="json",
        )
        assert r.status_code == 200, r.content
        assert r.data["status"] == "submitted"


class TestLessonAvailabilityGuard:
    def test_locked_lesson_blocks_start(self, setup):
        from academic.models import (
            Activity,
            AvailabilityNode,
            LessonAttempt,
        )
        c = _client(setup["instructor"])
        lesson = _lesson(c, setup["offering"])
        activity = Activity.objects.get(lesson_id=lesson["id"])
        AvailabilityNode.objects.create(
            owner_type="activity", owner_id=activity.id,
            condition_type="completion",
            params={"activity_id": 99999999, "state": "complete"},
            description="Finish the prerequisite first.",
            order=0,
        )

        s = _client(setup["student"])
        r = s.post(f"{LESSONS_URL}{lesson['id']}/start/", {}, format="json")
        assert r.status_code == 403, r.content
        assert "Finish the prerequisite first." in str(r.data["detail"])
        assert not LessonAttempt.objects.filter(
            lesson_id=lesson["id"], student=setup["student"],
        ).exists()

        # Remove the condition: starting the lesson now works.
        AvailabilityNode.objects.filter(
            owner_type="activity", owner_id=activity.id,
        ).delete()
        r = s.post(f"{LESSONS_URL}{lesson['id']}/start/", {}, format="json")
        assert r.status_code == 201, r.content
