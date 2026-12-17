"""
Phase B tests — attendance + assessment exceptions + non-starters messaging.

Blackboard parity Phase B (docs/compare/blackboard-gap-analysis.md):
- Row #66: attendance meetings, present/late/absent/excused marks,
  lock, per-student ratios, gradebook sync as a weighted column.
- Row #61: per-student assessment exceptions (extra attempts,
  show/hide results windows).
- Row #50: bulk-message content non-starters.
"""

import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "TestPass123!"

MEETINGS_URL = "/api/attendance-meetings/"
EXCEPTIONS_URL = "/api/assessment-exceptions/"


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


@pytest.fixture
def instructor(db):
    return _user("attinstructor", "instructor")


@pytest.fixture
def student(db):
    return _user("attstudent", "student")


@pytest.fixture
def student2(db):
    return _user("attstudent2", "student")


@pytest.fixture
def offering(db, instructor):
    from academic.models import Course, CourseOffering
    from academic.models.institution import AcademicSession, Institution, Term

    suffix = uuid.uuid4().hex[:6]
    inst = Institution.objects.create(
        name=f"Att Inst {suffix}",
        short_name=f"AI{suffix}",
    )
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
        code=f"AT{suffix}",
        start_date=date(2026, 9, 1),
        end_date=date(2026, 12, 20),
        registration_open=date(2026, 8, 1),
        registration_close=date(2026, 9, 15),
        add_deadline=date(2026, 9, 10),
        drop_deadline=date(2026, 9, 20),
        grade_submission_deadline=date(2026, 12, 20),
    )
    course = Course.objects.create(
        code=f"ATT{suffix}",
        title="Attendance 101",
        institution=inst,
        credits=3,
    )
    return CourseOffering.objects.create(
        course=course,
        term=term,
        section="01",
        instructor=instructor,
        status="open",
        capacity=30,
    )


@pytest.fixture
def enrollments(db, offering, student, student2):
    from academic.models import Enrollment

    return [
        Enrollment.objects.create(
            student=s,
            course_offering=offering,
            status="active",
            enrollment_source="test",
        )
        for s in (student, student2)
    ]


@pytest.fixture
def meeting(db, offering, instructor):
    from academic.models import AttendanceMeeting

    return AttendanceMeeting.objects.create(
        offering=offering,
        meeting_date=date(2026, 9, 15),
        topic="Week 3 lab",
        created_by=instructor,
    )


@pytest.fixture
def assessment(db, offering, instructor):
    from assessment.models import Assessment

    return Assessment.objects.create(
        course_offering=offering,
        title="Quiz 1",
        max_attempts=2,
        show_results_after=True,
        created_by=instructor,
    )


def _client(user):
    c = APIClient(SERVER_NAME=TEST_DOMAIN)
    c.force_authenticate(user)
    return c


# ── Attendance marking ───────────────────────────────────────────────────────


class TestAttendanceMarking:
    def test_instructor_marks_meeting(self, meeting, enrollments, instructor):
        c = _client(instructor)
        r = c.post(
            f"{MEETINGS_URL}{meeting.id}/mark/",
            {
                "records": [
                    {"enrollment_id": enrollments[0].id, "status": "present"},
                    {"enrollment_id": enrollments[1].id, "status": "excused"},
                ]
            },
            format="json",
        )
        assert r.status_code == 200, r.data
        statuses = {x["enrollment"]: x["status"] for x in r.data}
        assert statuses[enrollments[0].id] == "present"
        assert statuses[enrollments[1].id] == "excused"

    def test_remark_overwrites(self, meeting, enrollments, instructor):
        c = _client(instructor)
        c.post(
            f"{MEETINGS_URL}{meeting.id}/mark/",
            {"records": [{"enrollment_id": enrollments[0].id, "status": "absent"}]},
            format="json",
        )
        r = c.post(
            f"{MEETINGS_URL}{meeting.id}/mark/",
            {"records": [{"enrollment_id": enrollments[0].id, "status": "late"}]},
            format="json",
        )
        assert r.status_code == 200
        statuses = {x["enrollment"]: x["status"] for x in r.data}
        assert statuses[enrollments[0].id] == "late"

    def test_student_cannot_mark(self, meeting, student):
        c = _client(student)
        r = c.post(
            f"{MEETINGS_URL}{meeting.id}/mark/",
            {"records": [{"enrollment_id": 1, "status": "present"}]},
            format="json",
        )
        assert r.status_code == 403

    def test_invalid_status_rejected(self, meeting, enrollments, instructor):
        c = _client(instructor)
        r = c.post(
            f"{MEETINGS_URL}{meeting.id}/mark/",
            {"records": [{"enrollment_id": enrollments[0].id, "status": "nope"}]},
            format="json",
        )
        assert r.status_code == 400

    def test_locked_meeting_rejects_marks(self, meeting, enrollments, instructor):
        meeting.records_locked = True
        meeting.save()
        c = _client(instructor)
        r = c.post(
            f"{MEETINGS_URL}{meeting.id}/mark/",
            {"records": [{"enrollment_id": enrollments[0].id, "status": "present"}]},
            format="json",
        )
        assert r.status_code == 400
        assert "locked" in str(r.data).lower()

    def test_lock_and_unlock(self, meeting, instructor):
        c = _client(instructor)
        r = c.post(f"{MEETINGS_URL}{meeting.id}/lock/")
        assert r.status_code == 200
        assert r.data["records_locked"] is True
        r = c.post(f"{MEETINGS_URL}{meeting.id}/unlock/")
        assert r.status_code == 200
        assert r.data["records_locked"] is False

    def test_grid_returns_roster_with_ratios(self, meeting, enrollments, instructor):
        from academic.services.attendance_service import mark_attendance

        mark_attendance(
            meeting=meeting,
            entries=[
                {"enrollment_id": enrollments[0].id, "status": "present"},
                {"enrollment_id": enrollments[1].id, "status": "absent"},
            ],
            actor=instructor,
        )

        c = _client(instructor)
        r = c.get(f"{MEETINGS_URL}{meeting.id}/grid/")
        assert r.status_code == 200
        rows = {x["enrollment_id"]: x for x in r.data["rows"]}
        assert rows[enrollments[0].id]["status"] == "present"
        assert rows[enrollments[0].id]["attendance_ratio"] == 1.0
        assert rows[enrollments[1].id]["attendance_ratio"] == 0.0

    def test_ratio_math_late_half_credit(self, offering, enrollments, instructor):
        """(present + 0.5*late) / (total - excused)."""
        from academic.models import AttendanceMeeting
        from academic.services.attendance_service import (
            attendance_summary,
            mark_attendance,
        )

        dates = [date(2026, 9, 1), date(2026, 9, 8), date(2026, 9, 15), date(2026, 9, 22)]
        statuses = ["present", "late", "absent", "excused"]
        for d, s in zip(dates, statuses, strict=False):
            m = AttendanceMeeting.objects.create(
                offering=offering,
                meeting_date=d,
            )
            mark_attendance(
                meeting=m,
                entries=[
                    {"enrollment_id": enrollments[0].id, "status": s},
                ],
                actor=instructor,
            )

        summary = attendance_summary(enrollments[0])
        assert summary["total_meetings"] == 4
        # (1 + 0.5*1) / (4 - 1 excused) = 1.5/3 = 0.5
        assert summary["attendance_ratio"] == 0.5

    def test_gradebook_sync_creates_weighted_column(
        self,
        offering,
        enrollments,
        meeting,
        instructor,
    ):
        from academic.models.gradebook import ScoreEntry
        from academic.services.attendance_service import (
            mark_attendance,
            sync_to_gradebook,
        )

        mark_attendance(
            meeting=meeting,
            entries=[
                {"enrollment_id": enrollments[0].id, "status": "present"},
                {"enrollment_id": enrollments[1].id, "status": "absent"},
            ],
            actor=instructor,
        )

        component = sync_to_gradebook(offering, weight=10, actor=instructor)
        assert component.name == "Attendance"
        assert component.weight == Decimal("10.00")

        entry = ScoreEntry.objects.get(
            student=enrollments[0].student,
            component=component,
        )
        assert entry.status == "graded"
        assert entry.earned_score == Decimal("100.00")

    def test_sync_is_idempotent(self, offering, enrollments, meeting, instructor):
        from academic.services.attendance_service import sync_to_gradebook

        c1 = sync_to_gradebook(offering, weight=10, actor=instructor)
        c2 = sync_to_gradebook(offering, weight=10, actor=instructor)
        assert c1.id == c2.id
        from academic.models.gradebook import AssessmentComponent

        assert (
            AssessmentComponent.objects.filter(
                course_offering=offering,
                name="Attendance",
            ).count()
            == 1
        )


# ── Assessment exceptions ────────────────────────────────────────────────────


class TestAssessmentExceptions:
    def test_instructor_grants_extra_attempt(self, assessment, student, instructor):
        c = _client(instructor)
        r = c.post(
            EXCEPTIONS_URL,
            {
                "assessment": assessment.id,
                "student": student.id,
                "extra_attempts": 2,
                "reason": "Medical leave",
            },
            format="json",
        )
        assert r.status_code == 201, r.data
        assert r.data["extra_attempts"] == 2

    def test_effective_attempts_respect_exception(self, assessment, student):
        from assessment.models import AssessmentException
        from assessment.services.exception_service import effective_max_attempts

        AssessmentException.objects.create(
            assessment=assessment,
            student=student,
            extra_attempts=3,
        )
        assert effective_max_attempts(assessment, student) == 5  # 2 + 3

    def test_unlimited_stays_unlimited(self, assessment, student):
        from assessment.models import AssessmentException
        from assessment.services.exception_service import effective_max_attempts

        assessment.max_attempts = 0
        assessment.save()
        AssessmentException.objects.create(
            assessment=assessment,
            student=student,
            extra_attempts=2,
        )
        assert effective_max_attempts(assessment, student) == 0

    def test_show_results_window_overrides(
        self,
        assessment,
        student,
        instructor,
    ):
        from assessment.models import AssessmentException
        from assessment.services.exception_service import results_visible_to

        assessment.show_results_after = False
        assessment.save()
        assert results_visible_to(assessment, student)[0] is False

        AssessmentException.objects.create(
            assessment=assessment,
            student=student,
            show_results_at=timezone.now() - timedelta(hours=1),
        )
        visible, reason = results_visible_to(assessment, student)
        assert visible is True
        assert "instructor" in reason.lower()

    def test_hide_results_window_hides(self, assessment, student):
        from assessment.models import AssessmentException
        from assessment.services.exception_service import results_visible_to

        assessment.show_results_after = True
        assessment.save()
        AssessmentException.objects.create(
            assessment=assessment,
            student=student,
            hide_results_at=timezone.now() - timedelta(minutes=5),
        )
        visible, reason = results_visible_to(assessment, student)
        assert visible is False
        assert "no longer" in reason.lower()

    def test_exception_requires_something(self, assessment, student, instructor):
        c = _client(instructor)
        r = c.post(
            EXCEPTIONS_URL,
            {
                "assessment": assessment.id,
                "student": student.id,
                "reason": "empty grant",
            },
            format="json",
        )
        assert r.status_code == 400

    def test_student_cannot_grant_exceptions(self, assessment, student):
        c = _client(student)
        r = c.post(
            EXCEPTIONS_URL,
            {
                "assessment": assessment.id,
                "student": student.id,
                "extra_attempts": 99,
            },
            format="json",
        )
        assert r.status_code == 403

    def test_stranger_instructor_cannot_grant(self, assessment, student):
        stranger = _user("attstranger", "instructor")
        c = _client(stranger)
        r = c.post(
            EXCEPTIONS_URL,
            {
                "assessment": assessment.id,
                "student": student.id,
                "extra_attempts": 1,
            },
            format="json",
        )
        assert r.status_code == 403


# ── Non-starters messaging ───────────────────────────────────────────────────


class TestNonStarters:
    def test_bulk_message_reaches_only_non_starters(
        self,
        offering,
        enrollments,
        student,
        student2,
        instructor,
    ):
        from academic.models import ContentItem, ContentProgress
        from academic.models.course import CourseModule

        # student2 has started content; student has not
        module = CourseModule.objects.create(
            course=offering.course,
            title="M1",
            order=1,
            is_published=True,
        )
        item = ContentItem.objects.create(
            module=module,
            title="Reading",
            content_type="rich_text",
            order=1,
            is_published=True,
        )
        ContentProgress.objects.create(
            enrollment=enrollments[1],
            content_item=item,
            started_at=timezone.now(),
        )

        c = _client(instructor)
        r = c.post(
            f"{EXCEPTIONS_URL}message-non-starters/",
            {"offering_id": offering.id, "subject": "Hello!", "body": "Please start."},
            format="json",
        )
        assert r.status_code == 200, r.data
        assert r.data["count"] == 1  # only the non-starter
        assert r.data["recipients"] == [student.email]

    def test_message_non_starters_endpoint(self, offering, enrollments, instructor):
        from academic.services.attendance_service import mark_attendance  # noqa: F401

        c = _client(instructor)
        r = c.post(
            f"{EXCEPTIONS_URL}message-non-starters/",
            {"offering_id": offering.id, "subject": "Hello!", "body": "Please start."},
            format="json",
        )
        assert r.status_code == 200, r.data
        assert r.data["count"] == 2  # nobody started anything
        from communications.models import InAppNotification

        assert InAppNotification.objects.filter(
            recipient=enrollments[0].student,
        ).exists()

    def test_empty_body_rejected(self, offering, instructor):
        c = _client(instructor)
        r = c.post(
            f"{EXCEPTIONS_URL}message-non-starters/",
            {"offering_id": offering.id, "subject": "x", "body": "  "},
            format="json",
        )
        assert r.status_code == 400
