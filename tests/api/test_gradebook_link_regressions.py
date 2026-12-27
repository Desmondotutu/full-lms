"""Regressions from the 27 Dec 2026 live Blackboard-parity test.

- UI-created assignments/quizzes never reached the gradebook (no
  grade_component was ever created/linked), so columns were missing and
  Overall Grade stayed "—".
- Blind marking unblinded itself on first grade save (no marking
  workflow) and never masked admins.
- Student gradebook offering picker (?member=1) had no backend test.
"""
import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser

TEST_DOMAIN = "test.localhost"
ASSIGNMENTS_URL = "/api/assignments/"


def _user(prefix, role):
    suffix = uuid.uuid4().hex[:8]
    return CustomUser.objects.create_user(
        email=f"{prefix}_{suffix}@aviatolms.com",
        password="test-pass-123",
        first_name=prefix.title(), last_name="Tester",
        role=role, is_active=True,
    )


def _client(user):
    c = APIClient(SERVER_NAME=TEST_DOMAIN)
    c.force_authenticate(user)
    return c


@pytest.fixture
def setup(db):
    from academic.models import (
        AcademicSession, Course, CourseOffering, Enrollment, Institution, Term,
    )
    suffix = uuid.uuid4().hex[:6]
    instructor = _user("gblinkinst", "instructor")
    student = _user("gblinkstu", "student")
    inst = Institution.objects.create(
        name=f"GB Inst {suffix}", short_name=f"GB{suffix}",
    )
    session = AcademicSession.objects.create(
        institution=inst, name="2026", start_date=date(2026, 1, 1),
        end_date=date(2026, 12, 31), is_current=True,
    )
    term = Term.objects.create(
        session=session, name="Fall 2026", code=f"GB{suffix}",
        start_date=date(2026, 9, 1), end_date=date(2026, 12, 20),
        registration_open=date(2026, 8, 1), registration_close=date(2026, 9, 15),
        add_deadline=date(2026, 9, 10), drop_deadline=date(2026, 9, 20),
        grade_submission_deadline=date(2026, 12, 20),
    )
    course = Course.objects.create(
        institution=inst, code=f"GBC{suffix}", title="GB Course", credits=3,
    )
    offering = CourseOffering.objects.create(
        course=course, term=term, section="01",
        instructor=instructor, status="open",
    )
    Enrollment.objects.create(
        student=student, course_offering=offering, status="active",
    )
    return {
        "course": course, "offering": offering,
        "student": student, "instructor": instructor,
    }


def _create_assignment(client, offering, **extra):
    r = client.post(
        ASSIGNMENTS_URL,
        {"offering": offering.id, "title": "Essay 1", **extra},
        format="json",
    )
    assert r.status_code == 201, r.content
    return r.data


class TestAssignmentGradebookLink:
    def test_ui_assignment_gets_column_and_grade_reaches_overall(self, setup):
        from academic.models import Assignment, ScoreEntry
        from academic.services import gradebook_service

        instructor_c = _client(setup["instructor"])
        data = _create_assignment(instructor_c, setup["offering"])
        assignment = Assignment.objects.get(pk=data["id"])
        assert assignment.grade_component_id is not None
        assert assignment.grade_component.name == "Essay 1"

        student_c = _client(setup["student"])
        r = student_c.post(
            f"{ASSIGNMENTS_URL}{data['id']}/submit/",
            {"text_content": "My answer"}, format="json",
        )
        assert r.status_code == 200, r.content
        r = instructor_c.post(
            f"{ASSIGNMENTS_URL}{data['id']}/grade/",
            {"submission": r.data["id"], "raw_grade": 75, "release": True},
            format="json",
        )
        assert r.status_code == 200, r.content

        entry = ScoreEntry.objects.get(
            student=setup["student"],
            component_id=assignment.grade_component_id,
        )
        assert entry.earned_score == Decimal("75.00")
        assert entry.is_posted is True

        result = gradebook_service.calculate_student(
            setup["offering"], setup["student"],
        )
        assert result["counted"] >= 1
        assert result["total"] == Decimal("75.00")

    def test_blind_assignment_holds_until_release_and_masks_admin(self, setup):
        from academic.models import ScoreEntry

        instructor_c = _client(setup["instructor"])
        data = _create_assignment(
            instructor_c, setup["offering"],
            title="Blind essay", blind_marking=True,
        )
        student_c = _client(setup["student"])
        r = student_c.post(
            f"{ASSIGNMENTS_URL}{data['id']}/submit/",
            {"text_content": "Anonymous work"}, format="json",
        )
        assert r.status_code == 200, r.content
        submission_id = r.data["id"]

        # Grade without releasing: must stay ready-for-release + masked,
        # even though marking_workflow is off.
        r = instructor_c.post(
            f"{ASSIGNMENTS_URL}{data['id']}/grade/",
            {"submission": submission_id, "raw_grade": 80, "release": False},
            format="json",
        )
        assert r.status_code == 200, r.content
        assert r.data[0]["workflow_state"] == "readyforrelease"
        assert r.data[0]["student"] is None
        assert r.data[0]["student_name"].startswith("Anon #")

        # Admins are masked too while blind.
        admin_c = _client(_user("gblinkadmin", "platform_admin"))
        r = admin_c.get(f"{ASSIGNMENTS_URL}{data['id']}/submissions/")
        assert r.status_code == 200, r.content
        assert r.data[0]["student_name"] is None
        assert r.data[0]["anonymous_id"].startswith("Anon #")

        # Unreleased grade must not leak into the student gradebook.
        entry = ScoreEntry.objects.get(student=setup["student"])
        assert entry.is_posted is False
        r = student_c.get(f"{ASSIGNMENTS_URL}{data['id']}/my-grade/")
        assert r.status_code == 404


class TestQuizGradebookLink:
    def test_scored_attempt_syncs_counted_score(self, setup):
        from academic.models import ScoreEntry
        from assessment.models import Assessment, AssessmentAttempt
        from assessment.services.gradebook_sync import sync_attempt_to_gradebook

        assessment = Assessment.objects.create(
            course_offering=setup["offering"], title="Quiz 1",
            status="published", total_points=Decimal("3"),
            grading_method="highest", show_results_after=True,
        )
        assert assessment.grade_component_id is not None

        def attempt(number, percentage):
            return AssessmentAttempt.objects.create(
                assessment=assessment, student=setup["student"],
                attempt_number=number, status="submitted",
                deadline_at=timezone.now() + timedelta(minutes=10),
                submitted_at=timezone.now(),
                total_score=Decimal("3") * percentage / Decimal("100"),
                percentage=percentage,
            )

        sync_attempt_to_gradebook(attempt(1, Decimal("66.67")))
        entry = ScoreEntry.objects.get(
            student=setup["student"],
            component_id=assessment.grade_component_id,
        )
        assert entry.earned_score == Decimal("2.00")
        assert entry.is_posted is True

        # A better second attempt replaces it (highest method).
        sync_attempt_to_gradebook(attempt(2, Decimal("100")))
        entry.refresh_from_db()
        assert entry.earned_score == Decimal("3.00")


class TestStudentOfferingPicker:
    def test_member_filter_returns_enrolled_offering_only(self, setup):
        student_c = _client(setup["student"])
        r = student_c.get("/api/offerings/?member=1")
        assert r.status_code == 200, r.content
        rows = r.data["results"] if isinstance(r.data, dict) else r.data
        ids = [row["id"] for row in rows]
        assert setup["offering"].id in ids

        outsider_c = _client(_user("gblinkout", "student"))
        r = outsider_c.get("/api/offerings/?member=1")
        assert r.status_code == 200, r.content
        rows = r.data["results"] if isinstance(r.data, dict) else r.data
        assert setup["offering"].id not in [row["id"] for row in rows]


class TestHealthChecks:
    def test_storage_health_is_not_a_stub(self):
        from core_platform.observability import check_storage_health
        assert check_storage_health()["status"] == "healthy"

    def test_celery_eager_mode_is_healthy(self, settings):
        from core_platform.observability import check_celery_health
        settings.CELERY_TASK_ALWAYS_EAGER = True
        assert check_celery_health()["status"] == "healthy"


class TestDirectMessage:
    def test_dm_private_idempotent_and_latest_messages(self, setup):
        student_c = _client(setup["student"])
        r = student_c.post(
            "/api/chat/channels/dm/",
            {"offering": setup["offering"].id, "user_id": setup["instructor"].id},
            format="json",
        )
        assert r.status_code == 200, r.content
        assert r.data["kind"] == "dm"
        channel_id = r.data["id"]
        # Idempotent: opening again returns the same channel.
        r2 = _client(setup["instructor"]).post(
            "/api/chat/channels/dm/",
            {"offering": setup["offering"].id, "user_id": setup["student"].id},
            format="json",
        )
        assert r2.data["id"] == channel_id
        # Send > one old page (25) of messages; latest must be returned.
        for i in range(30):
            rr = student_c.post(
                f"/api/chat/channels/{channel_id}/messages/",
                {"body": f"msg {i}"}, format="json",
            )
            assert rr.status_code == 201, rr.content
        r = _client(setup["instructor"]).get(
            f"/api/chat/channels/{channel_id}/messages/"
        )
        assert r.status_code == 200, r.content
        rows = r.data["results"] if isinstance(r.data, dict) else r.data
        bodies = [m["body"] for m in rows]
        assert bodies[-1] == "msg 29"
        assert len(bodies) == 30
        # A non-participant staff/admin cannot read the DM.
        outsider = _user("dmadmin", "platform_admin")
        r = _client(outsider).get(f"/api/chat/channels/{channel_id}/messages/")
        assert r.status_code in (403, 404), r.content
        r = _client(outsider).get("/api/chat/channels/")
        rows = r.data["results"] if isinstance(r.data, dict) else r.data
        assert channel_id not in [row["id"] for row in rows]

    def test_dm_rejects_non_participant(self, setup):
        outsider = _user("dmout", "student")
        r = _client(setup["student"]).post(
            "/api/chat/channels/dm/",
            {"offering": setup["offering"].id, "user_id": outsider.id},
            format="json",
        )
        assert r.status_code == 400, r.content


class TestGroupsSelfEnroll:
    def test_create_set_group_and_student_join(self, setup):
        instructor_c = _client(setup["instructor"])
        r = instructor_c.post(
            "/api/group-sets/",
            {
                "offering": setup["offering"].id, "name": "Project groups",
                "enroll_type": "self_enrollment",
            },
            format="json",
        )
        assert r.status_code == 201, r.content
        set_id = r.data["id"]
        r = instructor_c.post(
            f"/api/group-sets/{set_id}/add_group/",
            {"name": "Group 1"}, format="json",
        )
        assert r.status_code == 201, r.content
        group_id = r.data["id"]
        student_c = _client(setup["student"])
        r = student_c.post(
            f"/api/group-sets/{set_id}/join/",
            {"group_id": group_id}, format="json",
        )
        assert r.status_code in (200, 201), r.content
        r = student_c.get(f"/api/group-sets/?offering={setup['offering'].id}")
        assert r.status_code == 200, r.content
        rows = r.data["results"] if isinstance(r.data, dict) else r.data
        memberships = rows[0]["groups"][0]["memberships"]
        assert len(memberships) == 1
        assert memberships[0]["is_me"] is True


class TestModuleContentCount:
    def test_recursive_and_student_published_only(self, setup):
        from academic.models import ContentItem, CourseModule
        from academic.api.course_serializers import CourseModuleSerializer

        parent = CourseModule.objects.create(
            course=setup["course"], title="Parent", order=1,
        )
        child = CourseModule.objects.create(
            course=setup["course"], parent=parent, title="Child", order=1,
        )
        ContentItem.objects.create(
            module=parent, title="Pub", content_type="rich_text",
            order=1, is_published=True,
        )
        ContentItem.objects.create(
            module=child, title="Draft", content_type="rich_text",
            order=1, is_published=False,
        )
        ContentItem.objects.create(
            module=child, title="Pub2", content_type="rich_text",
            order=2, is_published=True,
        )

        class Req:
            def __init__(self, user):
                self.user = user

        staff = CourseModuleSerializer(
            parent, context={"request": Req(setup["instructor"])},
        ).data
        assert staff["content_count"] == 3
        learner = CourseModuleSerializer(
            parent, context={"request": Req(setup["student"])},
        ).data
        assert learner["content_count"] == 2


class TestCourseListMembership:
    def test_viewer_is_member_for_enrolled_student(self, setup):
        r = _client(setup["student"]).get("/api/courses/")
        assert r.status_code == 200, r.content
        rows = r.data["results"] if isinstance(r.data, dict) else r.data
        mine = [row for row in rows if row["id"] == setup["course"].id]
        assert mine and mine[0]["viewer_is_member"] is True
        outsider = _user("courselistout", "student")
        r = _client(outsider).get("/api/courses/")
        rows = r.data["results"] if isinstance(r.data, dict) else r.data
        mine = [row for row in rows if row["id"] == setup["course"].id]
        assert mine and mine[0]["viewer_is_member"] is False


class TestBlindReceiptMasking:
    """27 Dec 2026 verification follow-up: the Submission receipts
    table listed the real student name for a blind-marking assignment
    while the grading dialog showed "Anon #N" — de-anonymizing by
    timing. Staff receipts must mask blind assignments until release;
    the student's own receipt stays unmasked."""

    def test_staff_receipts_mask_blind_assignment_until_release(self, setup):
        instructor_c = _client(setup["instructor"])
        data = _create_assignment(
            instructor_c, setup["offering"],
            title="Blind receipts", blind_marking=True,
        )
        student_c = _client(setup["student"])
        r = student_c.post(
            f"{ASSIGNMENTS_URL}{data['id']}/submit/",
            {"text_content": "Anonymous work"}, format="json",
        )
        assert r.status_code == 200, r.content
        submission_id = r.data["id"]
        student = setup["student"]
        real_name = student.get_full_name()

        def receipts(client):
            r = client.get(f"/api/receipts/?assignment={data['id']}")
            assert r.status_code == 200, r.content
            rows = r.data["results"] if isinstance(r.data, dict) else r.data
            assert len(rows) == 1, rows
            return rows[0], r.content.decode()

        # Staff (instructor + admin) see only the anonymous label.
        for client in (instructor_c,
                       _client(_user("receiptadmin", "platform_admin"))):
            row, payload = receipts(client)
            assert row["student"] is None
            assert row["student_name"] == f"Anon #{submission_id}"
            assert real_name not in payload
            assert student.email not in payload

        # The student still sees their own identity.
        row, _ = receipts(student_c)
        assert row["student"] == student.id
        assert row["student_name"] == real_name

        # Grading without release keeps the mask; release lifts it.
        r = instructor_c.post(
            f"{ASSIGNMENTS_URL}{data['id']}/grade/",
            {"submission": submission_id, "raw_grade": 80,
             "release": False},
            format="json",
        )
        assert r.status_code == 200, r.content
        row, payload = receipts(instructor_c)
        assert row["student_name"] == f"Anon #{submission_id}"
        assert real_name not in payload

        r = instructor_c.post(
            f"{ASSIGNMENTS_URL}{data['id']}/grade/",
            {"submission": submission_id, "raw_grade": 80,
             "release": True},
            format="json",
        )
        assert r.status_code == 200, r.content
        row, _ = receipts(instructor_c)
        assert row["student"] == student.id
        assert row["student_name"] == real_name
