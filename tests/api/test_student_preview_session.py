"""
Tests for session-backed Student Preview (Blackboard row #41).

- POST /api/progress-reports/student-preview/enter/  {course_id}
- POST /api/progress-reports/student-preview/exit/
- GET  /api/progress-reports/student-preview/state/
- GET  /api/student/my-courses/  (preview course appended with learner eyes)
"""

import uuid
from datetime import date

import pytest
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "TestPass123!"

BASE = "/api/progress-reports/student-preview"


def _user(prefix, role):
    suffix = uuid.uuid4().hex[:8]
    return CustomUser.objects.create_user(
        email=f"{prefix}_{suffix}@aviatolms.com",
        password=TEST_PASSWORD,
        first_name=prefix.title(),
        last_name="Tester",
        role=role,
        is_active=True,
    )


def _client(user):
    c = APIClient(SERVER_NAME=TEST_DOMAIN)
    c.force_authenticate(user)
    return c


@pytest.fixture
def setup(db):
    from academic.models import Course, CourseOffering
    from academic.models.institution import AcademicSession, Institution, Term

    suffix = uuid.uuid4().hex[:6]
    inst = Institution.objects.create(
        name=f"PV Inst {suffix}",
        short_name=f"PV{suffix}",
    )
    session = AcademicSession.objects.create(
        institution=inst,
        name="2026",
        start_date=date(2026, 1, 1),
        end_date=date(2027, 12, 31),
        is_current=True,
    )
    term = Term.objects.create(
        session=session,
        name="Spring 2027",
        code=f"SP{suffix}",
        start_date=date(2027, 1, 10),
        end_date=date(2027, 5, 20),
        registration_open=date(2026, 12, 1),
        registration_close=date(2027, 1, 31),
        add_deadline=date(2027, 1, 31),
        drop_deadline=date(2027, 2, 10),
        grade_submission_deadline=date(2027, 5, 20),
    )
    instructor = _user("pvinstructor", "instructor")
    course = Course.objects.create(
        code=f"PV{suffix}",
        title="Preview 101",
        institution=inst,
        credits=3,
    )
    offering = CourseOffering.objects.create(
        course=course,
        term=term,
        section="01",
        instructor=instructor,
        status="open",
        capacity=30,
    )
    return {
        "inst": inst,
        "term": term,
        "course": course,
        "offering": offering,
        "instructor": instructor,
    }


def _module_with_items(course, *, published=True, item_published=True):
    from academic.models import ContentItem, CourseModule

    mod = CourseModule.objects.create(
        course=course,
        title="Module 1",
        order=1,
        is_published=published,
    )
    item = ContentItem.objects.create(
        module=mod,
        title="Lesson 1",
        content_type="rich_text",
        order=1,
        is_published=item_published,
    )
    return mod, item


class TestStudentPreviewSession:
    def test_enter_requires_staff(self, setup):
        outsider = _user("pvoutsider", "student")
        c = _client(outsider)
        r = c.post(f"{BASE}/enter/", {"course_id": setup["course"].id}, format="json")
        assert r.status_code == 403, r.data

    def test_enter_sets_session_state(self, setup, instructor=None):
        c = _client(setup["instructor"])
        r = c.post(f"{BASE}/enter/", {"course_id": setup["course"].id}, format="json")
        assert r.status_code == 200, r.data
        assert r.data["active"] is True
        assert r.data["course_id"] == setup["course"].id

        r = c.get(f"{BASE}/state/")
        assert r.status_code == 200
        assert r.data["active"] is True
        assert r.data["course_code"] == setup["course"].code

    def test_exit_clears_state(self, setup):
        c = _client(setup["instructor"])
        c.post(f"{BASE}/enter/", {"course_id": setup["course"].id}, format="json")
        r = c.post(f"{BASE}/exit/")
        assert r.status_code == 200
        assert r.data["active"] is False
        r = c.get(f"{BASE}/state/")
        assert r.data["active"] is False

    def test_state_inactive_by_default(self, setup):
        c = _client(setup["instructor"])
        r = c.get(f"{BASE}/state/")
        assert r.status_code == 200
        assert r.data["active"] is False

    def test_state_clears_for_non_staff(self, setup):
        instructor2 = _user("pvinstructor2", "instructor")
        c = _client(instructor2)
        # Simulate another staff member leaving a stale flag in a shared
        # session store: force-set it directly, then verify state clears.
        session = c.session
        session["student_preview_course_id"] = setup["course"].id
        session.save()
        c.cookies[settings_session_cookie()] = session.session_key
        r = c.get(f"{BASE}/state/")
        assert r.status_code == 200
        assert r.data["active"] is False

    def test_my_courses_appends_preview_with_learner_eyes(self, setup):
        mod, item = _module_with_items(setup["course"], published=True, item_published=False)

        c = _client(setup["instructor"])
        # Before preview: instructor has no enrollments — no preview block.
        r = c.get("/api/student/my_courses/")
        assert r.status_code == 200, r.data
        assert "student_preview" not in r.data

        c.post(f"{BASE}/enter/", {"course_id": setup["course"].id}, format="json")
        r = c.get("/api/student/my_courses/")
        assert r.status_code == 200
        preview = r.data.get("student_preview")
        assert preview is not None
        assert preview["course_id"] == setup["course"].id
        assert preview["course_code"] == setup["course"].code
        # Learner eyes: the unpublished item appears locked with a reason.
        items = [i for m in preview["modules"] for i in m["content_items"]]
        target = next(i for i in items if i["id"] == item.id)
        assert target["locked"] is True
        assert "published" in target["lock_reason"].lower()
        assert target["progress_status"] == "not_started"

    def test_exit_removes_preview_from_my_courses(self, setup):
        _module_with_items(setup["course"])
        c = _client(setup["instructor"])
        c.post(f"{BASE}/enter/", {"course_id": setup["course"].id}, format="json")
        c.post(f"{BASE}/exit/")
        r = c.get("/api/student/my_courses/")
        assert "student_preview" not in r.data


def settings_session_cookie():
    from django.conf import settings

    return settings.SESSION_COOKIE_NAME
