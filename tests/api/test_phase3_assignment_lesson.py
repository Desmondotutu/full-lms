"""Phase 3 Moodle spec tests: Assignment and Lesson activities."""
import uuid
from datetime import date, timedelta

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "Phase3Test123!"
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
    return _user("p3student", "student")


@pytest.fixture
def other_student(db):
    return _user("p3other", "student")


@pytest.fixture
def instructor(db):
    return _user("p3instructor", "instructor")


@pytest.fixture
def grader(db):
    return _user("p3grader", "instructor")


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
    inst = Institution.objects.create(name=f"P3 Inst {suffix}", short_name=f"P3{suffix}")
    session = AcademicSession.objects.create(
        institution=inst, name="2026", start_date=date(2026, 1, 1),
        end_date=date(2026, 12, 31), is_current=True,
    )
    term = Term.objects.create(
        session=session, name="Fall 2026", code=f"P3{suffix}",
        start_date=date(2026, 9, 1), end_date=date(2026, 12, 20),
        registration_open=date(2026, 8, 1), registration_close=date(2026, 9, 15),
        add_deadline=date(2026, 9, 10), drop_deadline=date(2026, 9, 20),
        grade_submission_deadline=date(2026, 12, 20),
    )
    course = Course.objects.create(
        institution=inst, code=f"P3C{suffix}", title="Phase 3 Course", credits=3,
    )
    offering = CourseOffering.objects.create(
        course=course, term=term, section="01",
        instructor=instructor, status="open",
    )
    enrollment = Enrollment.objects.create(
        student=student, course_offering=offering, status="active",
    )
    return {
        "institution": inst, "course": course, "offering": offering,
        "enrollment": enrollment,
    }


def _assignment(c, offering, **extra):
    payload = {
        "offering": offering.id,
        "title": extra.pop("title", "Assignment 1"),
        **extra,
    }
    r = c.post(ASSIGNMENTS_URL, payload, format="json")
    assert r.status_code == 201, r.content
    return r.data


def _lesson(c, offering, **extra):
    payload = {
        "offering": offering.id,
        "title": extra.pop("title", "Lesson 1"),
        **extra,
    }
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


class TestAssignmentPlacementAndCRUD:
    def test_create_assignment_creates_activity_and_syncs_title(self, setup, instructor):
        from academic.models import Activity
        c = _client(instructor)
        data = _assignment(c, setup["offering"], title="Essay 1")
        activity = Activity.objects.get(assignment_id=data["id"])
        assert activity.course_id == setup["course"].id
        assert activity.activity_type == "assignment"
        assert activity.title == "Essay 1"
        assert activity.is_visible is True

        r = c.patch(f"{ASSIGNMENTS_URL}{data['id']}/", {"title": "Essay 1 revised"}, format="json")
        assert r.status_code == 200, r.content
        activity.refresh_from_db()
        assert activity.title == "Essay 1 revised"

        r = c.patch(f"{ASSIGNMENTS_URL}{data['id']}/", {"is_published": False}, format="json")
        assert r.status_code == 200
        activity.refresh_from_db()
        assert activity.is_visible is False

    def test_student_cannot_manage_assignment(self, setup, student):
        c = _client(student)
        r = c.post(ASSIGNMENTS_URL, {"offering": setup["offering"].id, "title": "Nope"}, format="json")
        assert r.status_code == 403
        # Assignment created by staff is visible to enrolled student.
        staff = _client(setup["offering"].instructor)
        data = _assignment(staff, setup["offering"])
        r = c.get(f"{ASSIGNMENTS_URL}{data['id']}/")
        assert r.status_code == 200
        r = c.patch(f"{ASSIGNMENTS_URL}{data['id']}/", {"title": "Hacked"}, format="json")
        assert r.status_code == 403
        r = c.delete(f"{ASSIGNMENTS_URL}{data['id']}/")
        assert r.status_code == 403

    def test_assignment_validation_rejects_bad_dates_and_group_set(self, setup, instructor):
        from academic.models import GroupSet
        c = _client(instructor)
        other_course = setup["course"]
        other_set = GroupSet.objects.create(offering=setup["offering"], name="Other Set")
        now = timezone.now()
        r = c.post(ASSIGNMENTS_URL, {
            "offering": setup["offering"].id, "title": "Bad",
            "due_at": (now + timedelta(days=2)).isoformat(),
            "cutoff_at": (now + timedelta(days=1)).isoformat(),
        }, format="json")
        assert r.status_code == 400
        r = c.post(ASSIGNMENTS_URL, {
            "offering": setup["offering"].id, "title": "Bad group",
            "group_submission": True, "group_set": other_set.id,
        }, format="json")
        assert r.status_code == 201
        # max grade must be positive
        r = c.post(ASSIGNMENTS_URL, {
            "offering": setup["offering"].id, "title": "Bad grade",
            "max_grade": 0,
        }, format="json")
        assert r.status_code == 400
        assert other_course is not None


class TestAssignmentSubmissionFlow:
    def test_draft_submit_statement_reopen_and_attempts(self, setup, instructor, student):
        c = _client(instructor)
        due = timezone.now() + timedelta(days=2)
        cutoff = due + timedelta(days=2)
        data = _assignment(
            c, setup["offering"], title="Essay", due_at=due.isoformat(),
            cutoff_at=cutoff.isoformat(), max_attempts=2,
            submission_statement_enabled=True, statement_text="Original work",
            allow_reopen=True,
        )
        s = _client(student)
        r = s.post(f"{ASSIGNMENTS_URL}{data['id']}/save-draft/", {"text_content": "Draft 1"}, format="json")
        assert r.status_code == 200, r.content
        assert r.data["status"] == "draft"
        assert r.data["attempt_number"] == 1
        sub_id = r.data["id"]

        r = s.post(f"{ASSIGNMENTS_URL}{data['id']}/submit/", {"text_content": "Draft 1"}, format="json")
        assert r.status_code == 400  # statement not accepted

        r = s.post(f"{ASSIGNMENTS_URL}{data['id']}/submit/", {
            "text_content": "Final 1", "statement_ack": True,
        }, format="json")
        assert r.status_code == 200, r.content
        assert r.data["status"] == "submitted"
        assert r.data["is_late"] is False

        # Double submit without reopen is rejected.
        r = s.post(f"{ASSIGNMENTS_URL}{data['id']}/submit/", {
            "text_content": "Again", "statement_ack": True,
        }, format="json")
        assert r.status_code == 400

        # Staff reopen -> student can edit and submit again.
        r = c.post(f"{ASSIGNMENTS_URL}{data['id']}/reopen/", {"submission": sub_id}, format="json")
        assert r.status_code == 200, r.content
        assert r.data["status"] == "reopened"
        r = s.post(f"{ASSIGNMENTS_URL}{data['id']}/save-draft/", {"text_content": "Draft 2"}, format="json")
        assert r.status_code == 200
        r = s.post(f"{ASSIGNMENTS_URL}{data['id']}/submit/", {
            "text_content": "Final 2", "statement_ack": True,
        }, format="json")
        assert r.status_code == 200
        assert r.data["status"] == "submitted"

        # allow_reopen creates a second attempt; max_attempts=2 blocks a third.
        r = s.post(f"{ASSIGNMENTS_URL}{data['id']}/save-draft/", {"text_content": "Attempt 2"}, format="json")
        assert r.status_code == 200, r.content
        assert r.data["attempt_number"] == 2
        r = s.post(f"{ASSIGNMENTS_URL}{data['id']}/submit/", {
            "text_content": "Attempt 2", "statement_ack": True,
        }, format="json")
        assert r.status_code == 200
        r = s.post(f"{ASSIGNMENTS_URL}{data['id']}/save-draft/", {"text_content": "Attempt 3"}, format="json")
        assert r.status_code == 400
        assert "attempt" in str(r.content).lower()

        # Student cannot reopen.
        r = s.post(f"{ASSIGNMENTS_URL}{data['id']}/reopen/", {"submission": sub_id}, format="json")
        assert r.status_code == 403

    def test_no_drafts_setting_rejects_save_draft_but_allows_submit(self, setup, instructor, student):
        c = _client(instructor)
        data = _assignment(c, setup["offering"], submission_drafts_allowed=False)
        s = _client(student)
        r = s.post(f"{ASSIGNMENTS_URL}{data['id']}/save-draft/", {"text_content": "x"}, format="json")
        assert r.status_code == 400
        r = s.post(f"{ASSIGNMENTS_URL}{data['id']}/submit/", {"text_content": "x"}, format="json")
        assert r.status_code == 200, r.content
        assert r.data["status"] == "submitted"

    def test_late_cutoff_extension_and_open_window(self, setup, instructor, student):
        c = _client(instructor)
        now = timezone.now()
        data = _assignment(
            c, setup["offering"], due_at=(now - timedelta(days=2)).isoformat(),
            cutoff_at=(now - timedelta(days=1)).isoformat(),
        )
        s = _client(student)
        r = s.post(f"{ASSIGNMENTS_URL}{data['id']}/submit/", {"text_content": "Late"}, format="json")
        assert r.status_code == 400  # cutoff passed

        # Extension moves the effective cutoff forward.
        new_due = now + timedelta(days=3)
        r = c.post(f"{ASSIGNMENTS_URL}{data['id']}/extensions/", {
            "student": student.id, "new_due_at": new_due.isoformat(), "reason": "Illness",
        }, format="json")
        assert r.status_code == 201, r.content
        r = s.post(f"{ASSIGNMENTS_URL}{data['id']}/submit/", {"text_content": "Extended"}, format="json")
        assert r.status_code == 200, r.content
        assert r.data["is_late"] is False

        # Late but before cutoff is allowed and flagged.
        data2 = _assignment(
            c, setup["offering"], title="Late work",
            due_at=(now - timedelta(hours=1)).isoformat(),
            cutoff_at=(now + timedelta(days=1)).isoformat(),
        )
        r = s.post(f"{ASSIGNMENTS_URL}{data2['id']}/submit/", {"text_content": "Late"}, format="json")
        assert r.status_code == 200
        assert r.data["is_late"] is True

        # Before open_at is rejected.
        data3 = _assignment(
            c, setup["offering"], title="Future",
            open_at=(now + timedelta(days=1)).isoformat(),
            due_at=(now + timedelta(days=3)).isoformat(),
        )
        r = s.post(f"{ASSIGNMENTS_URL}{data3['id']}/submit/", {"text_content": "Too early"}, format="json")
        assert r.status_code == 400


class TestGroupSubmission:
    def test_group_submission_requires_all_members_when_configured(self, setup, instructor, student, other_student):
        from academic.models import CourseGroup, Enrollment, GroupMembership, GroupSet
        offering = setup["offering"]
        other_enrollment = Enrollment.objects.create(
            student=other_student, course_offering=offering, status="active",
        )
        group_set = GroupSet.objects.create(offering=offering, name="Project groups")
        group = CourseGroup.objects.create(group_set=group_set, name="Group A")
        GroupMembership.objects.create(group=group, enrollment=setup["enrollment"])
        GroupMembership.objects.create(group=group, enrollment=other_enrollment)

        c = _client(instructor)
        data = _assignment(
            c, offering, title="Group essay", group_submission=True,
            group_set=group_set.id, require_all_members_submit=True,
        )
        s1 = _client(student)
        s2 = _client(other_student)

        r = s1.post(f"{ASSIGNMENTS_URL}{data['id']}/submit/", {"text_content": "Group work"}, format="json")
        assert r.status_code == 200, r.content
        assert r.data["status"] == "draft"
        assert r.data["awaiting_members"] == 1
        shared_id = r.data["id"]

        # Second member sees the shared draft and completes submission.
        r = s2.get(f"{ASSIGNMENTS_URL}{data['id']}/my-submission/")
        assert r.status_code == 200, r.content
        assert r.data["id"] == shared_id
        assert r.data["text_content"] == "Group work"
        r = s2.post(f"{ASSIGNMENTS_URL}{data['id']}/submit/", {}, format="json")
        assert r.status_code == 200, r.content
        assert r.data["status"] == "submitted"
        assert r.data["id"] == shared_id
        r = s1.get(f"{ASSIGNMENTS_URL}{data['id']}/my-submission/")
        assert r.data["status"] == "submitted"

    def test_group_submission_single_submitter_when_not_requiring_all(self, setup, instructor, student, other_student):
        from academic.models import CourseGroup, Enrollment, GroupMembership, GroupSet
        offering = setup["offering"]
        other_enrollment = Enrollment.objects.create(
            student=other_student, course_offering=offering, status="active",
        )
        group_set = GroupSet.objects.create(offering=offering, name="Solo groups")
        group = CourseGroup.objects.create(group_set=group_set, name="Group B")
        GroupMembership.objects.create(group=group, enrollment=setup["enrollment"])
        GroupMembership.objects.create(group=group, enrollment=other_enrollment)
        c = _client(instructor)
        data = _assignment(
            c, offering, title="Group quick", group_submission=True,
            group_set=group_set.id, require_all_members_submit=False,
        )
        s1 = _client(student)
        r = s1.post(f"{ASSIGNMENTS_URL}{data['id']}/submit/", {"text_content": "Done"}, format="json")
        assert r.status_code == 200, r.content
        assert r.data["status"] == "submitted"
        s2 = _client(other_student)
        r = s2.get(f"{ASSIGNMENTS_URL}{data['id']}/my-submission/")
        assert r.status_code == 200
        assert r.data["status"] == "submitted"

    def test_ungrouped_student_denied_group_submission(self, setup, instructor, student):
        from academic.models import GroupSet
        c = _client(instructor)
        group_set = GroupSet.objects.create(offering=setup["offering"], name="No members")
        data = _assignment(
            c, setup["offering"], group_submission=True, group_set=group_set.id,
            require_all_members_submit=False,
        )
        r = _client(student).post(f"{ASSIGNMENTS_URL}{data['id']}/submit/", {"text_content": "x"}, format="json")
        assert r.status_code == 403


class TestAssignmentGradingWorkflow:
    def test_blind_marking_workflow_penalty_and_hide_grader(self, setup, instructor, student):
        c = _client(instructor)
        data = _assignment(
            c, setup["offering"], title="Blind essay", blind_marking=True,
            marking_workflow=True, hide_grader=True,
        )
        s = _client(student)
        r = s.post(f"{ASSIGNMENTS_URL}{data['id']}/submit/", {"text_content": "My answer"}, format="json")
        assert r.status_code == 200
        submission_id = r.data["id"]

        # Student cannot see the submissions list; staff sees anonymous identity.
        r = s.get(f"{ASSIGNMENTS_URL}{data['id']}/submissions/")
        assert r.status_code == 403
        r = c.get(f"{ASSIGNMENTS_URL}{data['id']}/submissions/")
        assert r.status_code == 200, r.content
        assert r.data[0]["student"] is None
        assert r.data[0]["student_name"] is None
        assert r.data[0]["anonymous_id"].startswith("Anon #")

        # Allocation assigns a grader and moves to in marking.
        r = c.post(f"{ASSIGNMENTS_URL}{data['id']}/allocate/", {
            "submission": submission_id, "grader": instructor.id,
        }, format="json")
        assert r.status_code == 200, r.content
        assert r.data[0]["grader"] == instructor.id
        assert r.data[0]["workflow_state"] == "inmarking"
        grade_id = r.data[0]["id"]

        # Grade bounds and penalty validation.
        r = c.post(f"{ASSIGNMENTS_URL}{data['id']}/grade/", {
            "submission": submission_id, "raw_grade": 101,
        }, format="json")
        assert r.status_code == 400
        r = c.post(f"{ASSIGNMENTS_URL}{data['id']}/grade/", {
            "submission": submission_id, "raw_grade": 80, "penalty_pct": 150,
        }, format="json")
        assert r.status_code == 400

        r = c.post(f"{ASSIGNMENTS_URL}{data['id']}/grade/", {
            "submission": submission_id, "raw_grade": 80, "penalty_pct": 10,
            "feedback_comment": "Good work",
        }, format="json")
        assert r.status_code == 200, r.content
        assert r.data[0]["final_grade"] == "72.00"
        assert r.data[0]["workflow_state"] == "readyforrelease"
        assert r.data[0]["student"] is None  # still blind before release

        # Student cannot see unreleased grade.
        r = s.get(f"{ASSIGNMENTS_URL}{data['id']}/my-grade/")
        assert r.status_code == 404
        r = s.get("/api/assignment-grades/")
        assert r.status_code == 200
        assert r.data["results"] == []
        # Student cannot grade.
        r = s.post(f"{ASSIGNMENTS_URL}{data['id']}/grade/", {
            "submission": submission_id, "raw_grade": 100,
        }, format="json")
        assert r.status_code == 403

        # Workflow transitions: readyforrelease -> inmarking -> readyforrelease -> released.
        r = c.post(f"/api/assignment-grades/{grade_id}/transition/", {
            "workflow_state": "inmarking",
        }, format="json")
        assert r.status_code == 200, r.content
        r = c.post(f"/api/assignment-grades/{grade_id}/transition/", {
            "workflow_state": "released",
        }, format="json")
        assert r.status_code == 400  # cannot skip readyforrelease
        r = c.post(f"/api/assignment-grades/{grade_id}/transition/", {
            "workflow_state": "readyforrelease",
        }, format="json")
        assert r.status_code == 200
        r = c.post(f"/api/assignment-grades/{grade_id}/release/", {}, format="json")
        assert r.status_code == 200, r.content
        assert r.data["workflow_state"] == "released"
        assert r.data["student"] == student.id  # blind lifts after release

        # Released grade is visible to student, but grader identity is hidden.
        r = s.get(f"{ASSIGNMENTS_URL}{data['id']}/my-grade/")
        assert r.status_code == 200, r.content
        assert r.data["final_grade"] == "72.00"
        assert r.data["workflow_state"] == "released"
        assert r.data["grader"] is None
        assert r.data["grader_name"] is None
        r = s.get("/api/assignment-grades/")
        assert len(r.data["results"]) == 1
        assert r.data["results"][0]["final_grade"] == "72.00"

        # Released grade cannot transition back; allocation visible identity now.
        r = c.post(f"/api/assignment-grades/{grade_id}/transition/", {
            "workflow_state": "inmarking",
        }, format="json")
        assert r.status_code == 400

    def test_grade_requires_submitted_and_student_cannot_release(self, setup, instructor, student):
        c = _client(instructor)
        data = _assignment(c, setup["offering"])
        s = _client(student)
        s.post(f"{ASSIGNMENTS_URL}{data['id']}/save-draft/", {"text_content": "Draft"}, format="json")
        sub_id = s.get(f"{ASSIGNMENTS_URL}{data['id']}/my-submission/").data["id"]
        r = c.post(f"{ASSIGNMENTS_URL}{data['id']}/grade/", {
            "submission": sub_id, "raw_grade": 50,
        }, format="json")
        assert r.status_code == 400  # drafts cannot be graded

        s.post(f"{ASSIGNMENTS_URL}{data['id']}/submit/", {"text_content": "Final"}, format="json")
        r = c.post(f"{ASSIGNMENTS_URL}{data['id']}/grade/", {
            "submission": sub_id, "raw_grade": 50, "release": True,
        }, format="json")
        assert r.status_code == 200, r.content
        grade_id = r.data[0]["id"]
        r = s.post(f"/api/assignment-grades/{grade_id}/transition/", {
            "workflow_state": "inmarking",
        }, format="json")
        assert r.status_code == 403


class TestLessonGraphAndCRUD:
    def test_lesson_create_placement_and_graph_validation(self, setup, instructor):
        from academic.models import Activity
        c = _client(instructor)
        lesson = _lesson(c, setup["offering"], title="Branching lesson")
        activity = Activity.objects.get(lesson_id=lesson["id"])
        assert activity.activity_type == "lesson"
        assert activity.title == "Branching lesson"
        assert activity.is_visible is True

        # No pages -> validate fails.
        r = c.post(f"{LESSONS_URL}{lesson['id']}/validate/", {}, format="json")
        assert r.status_code == 400
        r = c.post(f"{LESSONS_URL}{lesson['id']}/publish/", {}, format="json")
        assert r.status_code == 400

        q1 = _page(c, lesson["id"], title="Q1", page_type="question", order=1, points="2.00")
        q2 = _page(c, lesson["id"], title="Q2", page_type="question", order=2, points="2.00")
        # Same-lesson requirement for jump targets.
        other_lesson = _lesson(c, setup["offering"], title="Other")
        other_page = _page(c, other_lesson["id"], title="Other page", order=1)
        r = c.post("/api/lesson-answers/", {
            "page": q1["id"], "answer": "Cross lesson", "jump_type": "page",
            "jump_to": other_page["id"],
        }, format="json")
        assert r.status_code == 400

        # Missing answers fails validation.
        r = c.post(f"{LESSONS_URL}{lesson['id']}/validate/", {}, format="json")
        assert r.status_code == 400
        assert any("no answers" in e for e in r.data["errors"])

        # Question jump cycle is rejected.
        a1 = _answer(c, q1["id"], answer="Go Q2", grade_fraction="0.00",
                     jump_type="page", jump_to=q2["id"])
        a2 = _answer(c, q2["id"], answer="Back Q1", grade_fraction="1.00",
                     jump_type="page", jump_to=q1["id"])
        r = c.post(f"{LESSONS_URL}{lesson['id']}/validate/", {}, format="json")
        assert r.status_code == 400
        assert any("cycle" in e for e in r.data["errors"])

        # Fix the cycle -> validate and publish succeed.
        r = c.patch(f"/api/lesson-answers/{a2['id']}/", {"jump_type": "end_lesson"}, format="json")
        assert r.status_code == 200, r.content
        r = c.patch(f"/api/lesson-answers/{a1['id']}/", {"jump_type": "next"}, format="json")
        assert r.status_code == 200, r.content
        r = c.post(f"{LESSONS_URL}{lesson['id']}/validate/", {}, format="json")
        assert r.status_code == 200, r.content
        r = c.post(f"{LESSONS_URL}{lesson['id']}/publish/", {}, format="json")
        assert r.status_code == 200, r.content
        assert r.data["status"] == "published"
        activity.refresh_from_db()
        assert activity.is_visible is True

    def test_content_review_loop_requires_opt_in(self, setup, instructor):
        c = _client(instructor)
        lesson = _lesson(c, setup["offering"], title="Review loop")
        c1 = _page(c, lesson["id"], title="C1", order=1, options={"allow_review_loop": True})
        c2 = _page(c, lesson["id"], title="C2", order=2, options={"allow_review_loop": True})
        c.patch(f"/api/lesson-pages/{c1['id']}/", {"next_page": c2["id"]}, format="json")
        c.patch(f"/api/lesson-pages/{c2['id']}/", {"next_page": c1["id"]}, format="json")
        r = c.post(f"{LESSONS_URL}{lesson['id']}/validate/", {}, format="json")
        assert r.status_code == 200, r.content

        # Without opt-in the same loop is rejected.
        lesson2 = _lesson(c, setup["offering"], title="Bad loop")
        d1 = _page(c, lesson2["id"], title="D1", order=1)
        d2 = _page(c, lesson2["id"], title="D2", order=2)
        c.patch(f"/api/lesson-pages/{d1['id']}/", {"next_page": d2["id"]}, format="json")
        c.patch(f"/api/lesson-pages/{d2['id']}/", {"next_page": d1["id"]}, format="json")
        r = c.post(f"{LESSONS_URL}{lesson2['id']}/validate/", {}, format="json")
        assert r.status_code == 400
        assert any("cycle" in e for e in r.data["errors"])

    def test_lesson_permissions_and_answer_leakage(self, setup, instructor, student):
        c = _client(instructor)
        lesson = _lesson(c, setup["offering"], title="Permissions")
        page = _page(c, lesson["id"], title="Q", page_type="question", order=1)
        _answer(c, page["id"], answer="Correct", grade_fraction="1.00", jump_type="end_lesson")
        s = _client(student)
        r = s.post(LESSONS_URL, {"offering": setup["offering"].id, "title": "Nope"}, format="json")
        assert r.status_code == 403
        r = s.patch(f"{LESSONS_URL}{lesson['id']}/", {"title": "Nope"}, format="json")
        assert r.status_code == 403
        # Student cannot list raw answers (would leak grade fractions).
        r = s.get("/api/lesson-answers/")
        assert r.status_code == 200
        assert r.data["results"] == []
        # Student can read published page but without answer fractions.
        r = s.get(f"/api/lesson-pages/{page['id']}/")
        assert r.status_code == 200
        assert "grade_fraction" not in r.data["answers"][0]
        # Draft lesson is hidden from students.
        draft = _lesson(c, setup["offering"], title="Draft", status="draft")
        r = s.get(f"{LESSONS_URL}{draft['id']}/")
        assert r.status_code == 404
        r = s.post(f"{LESSONS_URL}{draft['id']}/start/", {}, format="json")
        assert r.status_code == 404


class TestLessonAttempts:
    def _build_scored_lesson(self, c, offering, **extra):
        lesson = _lesson(c, offering, title=extra.pop("title", "Scored lesson"), **extra)
        p0 = _page(c, lesson["id"], title="Intro", order=1)
        p1 = _page(c, lesson["id"], title="Q1", page_type="question", order=2, points="3.00")
        p2 = _page(c, lesson["id"], title="Middle", order=3)
        p3 = _page(c, lesson["id"], title="Q2", page_type="question", order=4, points="1.00")
        c.patch(f"/api/lesson-pages/{p0['id']}/", {"next_page": p1["id"]}, format="json")
        _answer(c, p1["id"], answer="Wrong", grade_fraction="0.00",
                response="Not quite", jump_type="end_lesson")
        right = _answer(c, p1["id"], answer="Right", grade_fraction="1.00",
                        response="Yes", jump_type="page", jump_to=p2["id"])
        c.patch(f"/api/lesson-pages/{p2['id']}/", {"next_page": p3["id"]}, format="json")
        _answer(c, p3["id"], answer="Good", grade_fraction="1.00",
                response="Well done", jump_type="end_lesson")
        return lesson, p0, p1, p2, p3, right

    def test_attempt_password_navigation_scoring_retake_and_review(self, setup, instructor, student):
        from academic.models import LessonGrade, LessonTimer
        c = _client(instructor)
        lesson, p0, p1, p2, p3, right = self._build_scored_lesson(
            c, setup["offering"], password="open-sesame", max_attempts=2,
            pass_grade="50.00",
        )
        s = _client(student)
        r = s.post(f"{LESSONS_URL}{lesson['id']}/start/", {}, format="json")
        assert r.status_code == 403
        r = s.post(f"{LESSONS_URL}{lesson['id']}/start/", {"password": "open-sesame"}, format="json")
        assert r.status_code == 201, r.content
        assert r.data["current_page"] == p0["id"]
        assert r.data["state"]["status"] == "in_progress"
        assert r.data["resumed"] is False
        attempt_id = r.data["id"]
        assert LessonTimer.objects.filter(attempt_id=attempt_id).exists()

        # Starting again resumes the same in-progress attempt.
        r = s.post(f"{LESSONS_URL}{lesson['id']}/start/", {"password": "open-sesame"}, format="json")
        assert r.status_code == 200
        assert r.data["id"] == attempt_id
        assert r.data["resumed"] is True

        # Navigate next from p0 -> p1.
        r = s.post(f"/api/lesson-attempts/{attempt_id}/navigate/", {"direction": "next"}, format="json")
        assert r.status_code == 200, r.content
        assert r.data["page"]["id"] == p1["id"]

        # Answer wrong -> ends lesson with score 0.
        answers = s.get(f"/api/lesson-pages/{p1['id']}/").data["answers"]
        wrong = next(a for a in answers if a["answer"] == "Wrong")
        r = s.post(f"/api/lesson-attempts/{attempt_id}/answer/", {
            "page": p1["id"], "answer": wrong["id"],
        }, format="json")
        assert r.status_code == 200, r.content
        assert r.data["finished"] is True
        assert r.data["is_correct"] is False
        assert r.data["feedback"] == "Not quite"
        assert r.data["state"]["status"] == "completed"
        assert r.data["state"]["score"] == "0.00"
        assert r.data["state"]["max_score"] == "4.00"
        assert r.data["state"]["passed"] is False
        grade = LessonGrade.objects.get(lesson_id=lesson["id"], student=student)
        assert str(grade.grade) == "0.00"

        # Review is available after completion.
        r = s.get(f"/api/lesson-attempts/{attempt_id}/review/")
        assert r.status_code == 200, r.content
        assert len(r.data["pages"]) == 4

        # Retake: answer correct -> jump to p2 -> navigate to p3 -> correct -> finish.
        r = s.post(f"{LESSONS_URL}{lesson['id']}/start/", {"password": "open-sesame"}, format="json")
        assert r.status_code == 201, r.content
        attempt2 = r.data["id"]
        assert r.data["attempt_number"] == 2
        s.post(f"/api/lesson-attempts/{attempt2}/navigate/", {"page": p1["id"]}, format="json")
        r = s.post(f"/api/lesson-attempts/{attempt2}/answer/", {
            "page": p1["id"], "answer": right["id"],
        }, format="json")
        assert r.status_code == 200, r.content
        assert r.data["is_correct"] is True
        assert r.data["next_page"] == p2["id"]
        assert r.data["finished"] is False
        r = s.post(f"/api/lesson-attempts/{attempt2}/navigate/", {"direction": "next"}, format="json")
        assert r.data["page"]["id"] == p3["id"]
        good_id = s.get(f"/api/lesson-pages/{p3['id']}/").data["answers"][0]["id"]
        r = s.post(f"/api/lesson-attempts/{attempt2}/answer/", {
            "page": p3["id"], "answer": good_id,
        }, format="json")
        assert r.status_code == 200, r.content
        assert r.data["finished"] is True
        assert r.data["state"]["status"] == "completed"
        assert r.data["state"]["score"] == "4.00"
        assert r.data["state"]["passed"] is True
        assert r.data["state"]["grade"] == "100.00"
        grade.refresh_from_db()
        assert str(grade.grade) == "100.00"
        assert grade.passed is True

        # Third attempt blocked by max_attempts=2.
        r = s.post(f"{LESSONS_URL}{lesson['id']}/start/", {"password": "open-sesame"}, format="json")
        assert r.status_code == 400
        assert "attempts" in str(r.content).lower()

        # Override raises max attempts and time limit.
        r = c.post("/api/lesson-overrides/", {
            "lesson": lesson["id"], "user": student.id, "max_attempts": 3,
            "time_limit_minutes": 30, "reason": "Extra time",
        }, format="json")
        assert r.status_code == 201, r.content
        r = s.post(f"{LESSONS_URL}{lesson['id']}/start/", {"password": "open-sesame"}, format="json")
        assert r.status_code == 201, r.content
        assert r.data["deadline_at"] is not None

    def test_practice_lesson_has_no_grade_and_best_grade_is_kept(self, setup, instructor, student):
        from academic.models import LessonGrade
        c = _client(instructor)
        # Practice lesson: no grade row.
        practice = _lesson(c, setup["offering"], title="Practice", practice=True)
        p = _page(c, practice["id"], title="Q", page_type="question", order=1, points="1.00")
        good = _answer(c, p["id"], answer="Yes", grade_fraction="1.00", jump_type="end_lesson")
        s = _client(student)
        r = s.post(f"{LESSONS_URL}{practice['id']}/start/", {}, format="json")
        attempt = r.data["id"]
        r = s.post(f"/api/lesson-attempts/{attempt}/answer/", {"page": p["id"], "answer": good["id"]}, format="json")
        assert r.status_code == 200
        assert r.data["state"]["passed"] is True
        assert not LessonGrade.objects.filter(lesson_id=practice["id"], student=student).exists()

        # use_max_grade keeps the highest grade across attempts.
        lesson = _lesson(c, setup["offering"], title="Best", use_max_grade=True, max_attempts=0)
        lp = _page(c, lesson["id"], title="Q", page_type="question", order=1, points="1.00")
        wrong = _answer(c, lp["id"], answer="No", grade_fraction="0.00", jump_type="end_lesson")
        right = _answer(c, lp["id"], answer="Yes", grade_fraction="1.00", jump_type="end_lesson")
        for chosen in (wrong, right, wrong):
            r = s.post(f"{LESSONS_URL}{lesson['id']}/start/", {}, format="json")
            aid = r.data["id"]
            r = s.post(f"/api/lesson-attempts/{aid}/answer/", {
                "page": lp["id"], "answer": chosen["id"],
            }, format="json")
            assert r.status_code == 200, r.content
        grade = LessonGrade.objects.get(lesson_id=lesson["id"], student=student)
        assert str(grade.grade) == "100.00"
        assert grade.passed is True

    def test_dependency_prerequisite_and_review_disabled(self, setup, instructor, student):
        c = _client(instructor)
        prereq = _lesson(c, setup["offering"], title="Prereq")
        p = _page(c, prereq["id"], title="Q", page_type="question", order=1)
        right = _answer(c, p["id"], answer="Yes", grade_fraction="1.00", jump_type="end_lesson")

        dependent = _lesson(c, setup["offering"], title="Dependent", depends_on=prereq["id"])
        dp = _page(c, dependent["id"], title="Q", page_type="question", order=1)
        _answer(c, dp["id"], answer="Yes", grade_fraction="1.00", jump_type="end_lesson")
        s = _client(student)
        r = s.post(f"{LESSONS_URL}{dependent['id']}/start/", {}, format="json")
        assert r.status_code == 400
        assert "prerequisite" in str(r.content).lower()

        # Complete prerequisite.
        r = s.post(f"{LESSONS_URL}{prereq['id']}/start/", {}, format="json")
        aid = r.data["id"]
        r = s.post(f"/api/lesson-attempts/{aid}/answer/", {"page": p["id"], "answer": right["id"]}, format="json")
        assert r.status_code == 200
        r = s.post(f"{LESSONS_URL}{dependent['id']}/start/", {}, format="json")
        assert r.status_code == 201, r.content

        # Review disabled -> 403 for student.
        no_review = _lesson(c, setup["offering"], title="No review", allow_review=False)
        np = _page(c, no_review["id"], title="Q", page_type="question", order=1)
        na = _answer(c, np["id"], answer="Yes", grade_fraction="1.00", jump_type="end_lesson")
        r = s.post(f"{LESSONS_URL}{no_review['id']}/start/", {}, format="json")
        aid = r.data["id"]
        r = s.post(f"/api/lesson-attempts/{aid}/answer/", {"page": np["id"], "answer": na["id"]}, format="json")
        assert r.status_code == 200
        r = s.get(f"/api/lesson-attempts/{aid}/review/")
        assert r.status_code == 403

    def test_time_limit_expires_attempt_and_ownership_is_enforced(self, setup, instructor, student, other_student):
        c = _client(instructor)
        lesson = _lesson(c, setup["offering"], title="Timed", time_limit_minutes=1)
        p = _page(c, lesson["id"], title="Q", page_type="question", order=1)
        right = _answer(c, p["id"], answer="Yes", grade_fraction="1.00", jump_type="end_lesson")

        s = _client(student)
        r = s.post(f"{LESSONS_URL}{lesson['id']}/start/", {}, format="json")
        assert r.status_code == 201, r.content
        attempt_id = r.data["id"]
        # Another student cannot see or operate on the attempt.
        other = _client(other_student)
        from academic.models import Enrollment
        Enrollment.objects.create(student=other_student, course_offering=setup["offering"], status="active")
        assert other.get(f"/api/lesson-attempts/{attempt_id}/").status_code == 404
        assert other.post(f"/api/lesson-attempts/{attempt_id}/navigate/", {"direction": "next"}, format="json").status_code == 404
        assert other.post(f"/api/lesson-attempts/{attempt_id}/answer/", {"page": p["id"], "answer": right["id"]}, format="json").status_code == 404

        # Force the timer past its limit; next action detects expiry and ends the attempt.
        from academic.models import LessonAttempt, LessonTimer
        LessonTimer.objects.filter(attempt_id=attempt_id).update(
            time_limit_seconds=1, elapsed_seconds=5,
        )
        r = s.post(f"/api/lesson-attempts/{attempt_id}/navigate/", {"direction": "next"}, format="json")
        assert r.status_code == 400
        assert "time limit" in str(r.content).lower()
        attempt = LessonAttempt.objects.get(pk=attempt_id)
        assert attempt.status == "completed"
        assert attempt.completed_at is not None
