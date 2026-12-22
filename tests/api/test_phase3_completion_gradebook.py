"""Focused tests: Assignment/Lesson completion and gradebook sync."""
import uuid
from datetime import date

import pytest
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "Phase3CB123!"
ASSIGNMENTS_URL = "/api/assignments/"
LESSONS_URL = "/api/lessons/"

def _user(prefix, role, **extra):
    suffix = uuid.uuid4().hex[:8]
    return CustomUser.objects.create_user(
        email=f"{prefix}_{suffix}@aviatolms.com",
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

@pytest.fixture
def student(db):
    return _user("cbstudent", "student")

@pytest.fixture
def instructor(db):
    return _user("cbinstructor", "instructor")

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
    inst = Institution.objects.create(name=f"CB Inst {suffix}", short_name=f"CB{suffix}")
    session = AcademicSession.objects.create(
        institution=inst, name="2026", start_date=date(2026, 1, 1),
        end_date=date(2026, 12, 31), is_current=True,
    )
    term = Term.objects.create(
        session=session, name="Fall 2026", code=f"CB{suffix}",
        start_date=date(2026, 9, 1), end_date=date(2026, 12, 20),
        registration_open=date(2026, 8, 1), registration_close=date(2026, 9, 15),
        add_deadline=date(2026, 9, 10), drop_deadline=date(2026, 9, 20),
        grade_submission_deadline=date(2026, 12, 20),
    )
    course = Course.objects.create(
        institution=inst, code=f"CBC{suffix}", title="CB Course", credits=3,
    )
    offering = CourseOffering.objects.create(
        course=course, term=term, section="01",
        instructor=instructor, status="open",
    )
    enrollment = Enrollment.objects.create(
        student=student, course_offering=offering, status="active",
    )
    return {"institution": inst, "course": course, "offering": offering,
            "enrollment": enrollment, "student": student, "instructor": instructor}

def _assignment(c, offering, **extra):
    payload = {"offering": offering.id, "title": extra.pop("title", "Assignment 1"), **extra}
    r = c.post(ASSIGNMENTS_URL, payload, format="json")
    assert r.status_code == 201, r.content
    return r.data

def _lesson(c, offering, **extra):
    payload = {"offering": offering.id, "title": extra.pop("title", "Lesson 1"), **extra}
    r = c.post(LESSONS_URL, payload, format="json")
    assert r.status_code == 201, r.content
    return r.data

def _page(c, lesson_id, **extra):
    payload = {"lesson": lesson_id, **extra}
    r = c.post("/api/lesson-pages/", payload, format="json")
    assert r.status_code == 201, r.content
    return r.data

def _answer(c, page_id, **extra):
    payload = {"page": page_id, "answer": extra.pop("answer", "Option"), **extra}
    r = c.post("/api/lesson-answers/", payload, format="json")
    assert r.status_code == 201, r.content
    return r.data


class TestAssignmentCompletion:
    def test_submit_marks_activity_and_course_complete(self, setup):
        from academic.models import (
            Activity,
            ActivityCompletion,
            CourseCompletionCriteria,
            CourseCompletionSettings,
        )
        course = setup["course"]
        offering = setup["offering"]
        student = setup["student"]
        instructor = setup["instructor"]
        c = _client(instructor)
        data = _assignment(c, offering, title="Essay")
        activity = Activity.objects.get(assignment_id=data["id"])

        CourseCompletionSettings.objects.create(
            course=course, enabled=True, aggregation_method="all",
        )
        CourseCompletionCriteria.objects.create(
            course=course, criteria_type="activity",
            params={"activity_ids": [activity.id]}, order=0,
        )

        s = _client(student)
        r = s.post(f"{ASSIGNMENTS_URL}{data['id']}/submit/", {"text_content": "Final"}, format="json")
        assert r.status_code == 200, r.content

        comp = ActivityCompletion.objects.get(activity=activity, user=student)
        assert comp.is_complete

        r = s.get(f"/api/courses/{course.id}/completion/me/")
        assert r.status_code == 200, r.content
        assert r.data["status"] == "complete"


class TestLessonCompletion:
    def test_complete_lesson_marks_activity_pass_and_course_complete(self, setup):
        from academic.models import (
            Activity,
            ActivityCompletion,
            CourseCompletionCriteria,
            CourseCompletionSettings,
        )
        course = setup["course"]
        offering = setup["offering"]
        student = setup["student"]
        instructor = setup["instructor"]
        c = _client(instructor)
        lesson = _lesson(c, offering, title="Scored", pass_grade="50.00")
        p = _page(c, lesson["id"], title="Q", page_type="question", order=1, points="1.00")
        good = _answer(c, p["id"], answer="Yes", grade_fraction="1.00", jump_type="end_lesson")
        c.post(f"{LESSONS_URL}{lesson['id']}/publish/", {}, format="json")

        activity = Activity.objects.get(lesson_id=lesson["id"])
        CourseCompletionSettings.objects.create(
            course=course, enabled=True, aggregation_method="all",
        )
        CourseCompletionCriteria.objects.create(
            course=course, criteria_type="activity",
            params={"activity_ids": [activity.id]}, order=0,
        )

        s = _client(student)
        r = s.post(f"{LESSONS_URL}{lesson['id']}/start/", {}, format="json")
        assert r.status_code == 201, r.content
        attempt_id = r.data["id"]
        r = s.post(f"/api/lesson-attempts/{attempt_id}/answer/", {"page": p["id"], "answer": good["id"]}, format="json")
        assert r.status_code == 200, r.content

        comp = ActivityCompletion.objects.get(activity=activity, user=student)
        assert comp.state == "complete_pass"

        r = s.get(f"/api/courses/{course.id}/completion/me/")
        assert r.status_code == 200, r.content
        assert r.data["status"] == "complete"

    def test_failed_lesson_marks_complete_fail(self, setup):
        from academic.models import Activity, ActivityCompletion
        offering = setup["offering"]
        student = setup["student"]
        instructor = setup["instructor"]
        c = _client(instructor)
        lesson = _lesson(c, offering, title="Fail", pass_grade="50.00")
        p = _page(c, lesson["id"], title="Q", page_type="question", order=1, points="1.00")
        bad = _answer(c, p["id"], answer="No", grade_fraction="0.00", jump_type="end_lesson")
        c.post(f"{LESSONS_URL}{lesson['id']}/publish/", {}, format="json")

        activity = Activity.objects.get(lesson_id=lesson["id"])
        s = _client(student)
        r = s.post(f"{LESSONS_URL}{lesson['id']}/start/", {}, format="json")
        attempt_id = r.data["id"]
        r = s.post(f"/api/lesson-attempts/{attempt_id}/answer/", {"page": p["id"], "answer": bad["id"]}, format="json")
        assert r.status_code == 200, r.content

        comp = ActivityCompletion.objects.get(activity=activity, user=student)
        assert comp.state == "complete_fail"


class TestAssignmentGradebookSync:
    def test_grade_syncs_score_entry(self, setup):
        from academic.models import AssessmentComponent, ScoreEntry
        offering = setup["offering"]
        student = setup["student"]
        instructor = setup["instructor"]
        comp = AssessmentComponent.objects.create(
            course_offering=offering, name="Assignment col", max_score=100, weight=20,
        )
        c = _client(instructor)
        data = _assignment(c, offering, title="Gradeable", grade_component=comp.id, max_grade=50, pass_grade=35)
        s = _client(student)
        r = s.post(f"{ASSIGNMENTS_URL}{data['id']}/submit/", {"text_content": "Answer"}, format="json")
        assert r.status_code == 200
        sub_id = r.data["id"]
        r = c.post(f"{ASSIGNMENTS_URL}{data['id']}/grade/", {
            "submission": sub_id, "raw_grade": 40, "penalty_pct": 10, "release": True,
        }, format="json")
        assert r.status_code == 200, r.content

        entry = ScoreEntry.objects.get(student=student, component=comp)
        # 40/50 * 100 = 80, minus 10% penalty = 72
        assert entry.earned_score == 72
        assert entry.status == "graded"
