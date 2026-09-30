"""
Course copy (TG-6.2) and course-level teaching roles (TG-6.3) API tests.
"""
import uuid
from datetime import date

import pytest
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "TestPass123!"

COPY_URL = "/api/course-copy/copy/"
TA_URL = "/api/teaching-assignments/"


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
    return _user("copyinstructor", "instructor")


@pytest.fixture
def tenant_admin(db):
    return _user("copyadmin", "tenant_admin", is_staff=True)


@pytest.fixture
def ta_user(db):
    return _user("copyta", "instructor")


@pytest.fixture
def setup(db, instructor):
    """Institution/session/term/course/offering + a second term."""
    from academic.models.course import Course, CourseOffering
    from academic.models.institution import Institution, AcademicSession, Term

    suffix = uuid.uuid4().hex[:6]
    inst = Institution.objects.create(
        name=f"Copy Inst {suffix}", short_name=f"CP{suffix}"
    )
    session = AcademicSession.objects.create(
        institution=inst, name="2026", start_date=date(2026, 1, 1),
        end_date=date(2026, 12, 31), is_current=True,
    )
    term1 = Term.objects.create(
        session=session, name="Fall 2026", code=f"F26{suffix}",
        start_date=date(2026, 9, 1), end_date=date(2026, 12, 20),
        registration_open=date(2026, 8, 1), registration_close=date(2026, 9, 15),
        add_deadline=date(2026, 9, 10), drop_deadline=date(2026, 9, 20),
        grade_submission_deadline=date(2026, 12, 20),
    )
    term2 = Term.objects.create(
        session=session, name="Spring 2027", code=f"S27{suffix}",
        start_date=date(2027, 1, 10), end_date=date(2027, 5, 20),
        registration_open=date(2026, 11, 1), registration_close=date(2027, 1, 25),
        add_deadline=date(2027, 1, 20), drop_deadline=date(2027, 2, 1),
        grade_submission_deadline=date(2027, 5, 20),
    )
    course = Course.objects.create(
        code=f"COPY{suffix}", title="Copy Testing", institution=inst, credits=3,
    )
    offering = CourseOffering.objects.create(
        course=course, term=term1, section="01", instructor=instructor,
        status="open", capacity=25,
    )
    return {
        "institution": inst, "session": session, "term1": term1,
        "term2": term2, "course": course, "offering": offering,
    }


def _client(user):
    c = APIClient(SERVER_NAME=TEST_DOMAIN)
    c.force_authenticate(user)
    return c


# ── Course copy ──────────────────────────────────────────────────────────────

class TestCourseCopy:
    def test_instructor_copies_offering_to_new_term(self, instructor, setup):
        from academic.models import (
            AssessmentComponent, ContentItem, CourseModule,
        )
        from decimal import Decimal

        course = setup["course"]
        m1 = CourseModule.objects.create(
            course=course, title="Week 1", order=1, is_published=True,
        )
        ContentItem.objects.create(
            module=m1, title="Intro reading", content_type="rich_text",
            body="<p>Hello</p>", order=1, is_published=True,
        )
        AssessmentComponent.objects.create(
            course_offering=setup["offering"], name="Quiz 1",
            max_score=Decimal("20"), weight=Decimal("30"), order=1,
        )

        r = _client(instructor).post(
            COPY_URL,
            {"source_offering": setup["offering"].id,
             "target_term": setup["term2"].id, "section": "01"},
            format="json",
        )
        assert r.status_code == 201, r.content
        assert r.data["assessment_components_copied"] == 1

        from academic.models import CourseOffering
        new_off = CourseOffering.objects.get(pk=r.data["new_offering_id"])
        assert new_off.term_id == setup["term2"].id
        assert new_off.status == "draft"
        # Same-course copy: modules are shared at course level, not duplicated.
        assert r.data["modules_copied"] == 0
        assert "Same-course copy" in r.data["warnings"][0]
        # Assessments follow the new offering.
        assert new_off.assessment_components.count() == 1

    def test_cross_course_copy_duplicates_modules(self, instructor, setup):
        from academic.models import (
            ContentItem, Course, CourseModule,
        )

        course = setup["course"]
        m1 = CourseModule.objects.create(
            course=course, title="Unit 1", order=1, is_published=True,
        )
        ContentItem.objects.create(
            module=m1, title="Reading", content_type="rich_text",
            body="<p>x</p>", order=1, is_published=True,
        )
        target_course = Course.objects.create(
            code=f"CPCOPY{uuid.uuid4().hex[:6]}", title="Copy Target",
            institution=setup["institution"], credits=3,
        )
        r = _client(instructor).post(
            COPY_URL,
            {"source_offering": setup["offering"].id,
             "target_term": setup["term2"].id,
             "target_course": target_course.id, "section": "01"},
            format="json",
        )
        assert r.status_code == 201, r.content
        assert r.data["modules_copied"] == 1
        assert r.data["content_items_copied"] == 1
        # Copied modules start unpublished on the target course.
        assert list(
            target_course.modules.values_list("is_published", flat=True)
        ) == [False]

    def test_duplicate_section_rejected(self, instructor, setup):
        url = COPY_URL
        c = _client(instructor)
        payload = {
            "source_offering": setup["offering"].id,
            "target_term": setup["term2"].id,
            "section": "01",
        }
        assert c.post(url, payload, format="json").status_code == 201
        r2 = c.post(url, payload, format="json")
        assert r2.status_code == 400

    def test_student_cannot_copy(self, setup):
        student = _user("copystudent", "student")
        r = _client(student).post(
            COPY_URL,
            {"source_offering": setup["offering"].id,
             "target_term": setup["term2"].id},
            format="json",
        )
        assert r.status_code == 403

    def test_non_staff_instructor_cannot_copy_someone_elses_offering(
        self, setup, db,
    ):
        other = _user("otherinstructor", "instructor")
        r = _client(other).post(
            COPY_URL,
            {"source_offering": setup["offering"].id,
             "target_term": setup["term2"].id},
            format="json",
        )
        assert r.status_code == 403


# ── Teaching assignments ─────────────────────────────────────────────────────

class TestTeachingAssignments:
    def test_admin_assigns_ta_to_offering(self, tenant_admin, setup, ta_user):
        r = _client(tenant_admin).post(
            TA_URL,
            {"offering": setup["offering"].id, "user": ta_user.id,
             "role": "ta"},
            format="json",
        )
        assert r.status_code == 201, r.content
        assert r.data["role"] == "ta"

    def test_duplicate_assignment_rejected(self, tenant_admin, setup, ta_user):
        c = _client(tenant_admin)
        payload = {"offering": setup["offering"].id, "user": ta_user.id,
                   "role": "ta"}
        assert c.post(TA_URL, payload, format="json").status_code == 201
        r2 = c.post(TA_URL, {**payload, "role": "examiner"}, format="json")
        assert r2.status_code == 400  # one role per user per offering

    def test_student_cannot_hold_teaching_role(self, tenant_admin, setup):
        student = _user("tastudent", "student")
        r = _client(tenant_admin).post(
            TA_URL,
            {"offering": setup["offering"].id, "user": student.id,
             "role": "ta"},
            format="json",
        )
        assert r.status_code == 400

    def test_primary_instructor_duplicate_guard(self, instructor, setup):
        # The offering's primary instructor can't get an explicit instructor row.
        r = _client(instructor).post(
            TA_URL,
            {"offering": setup["offering"].id, "user": instructor.id,
             "role": "instructor"},
            format="json",
        )
        assert r.status_code == 400

    def test_unauthorized_user_cannot_assign(self, setup, ta_user):
        outsider = _user("taoutsider", "instructor")
        r = _client(outsider).post(
            TA_URL,
            {"offering": setup["offering"].id, "user": ta_user.id,
             "role": "ta"},
            format="json",
        )
        assert r.status_code == 403

    def test_ta_can_moderate_chat_via_assignment(
        self, tenant_admin, setup, ta_user, instructor,
    ):
        """TG-6.3 ↔ TG-6.1 integration: assigned TAs moderate chat."""
        from academic.models import ChatChannel

        offering = setup["offering"]
        TeachingAssignment = None
        from academic.models import TeachingAssignment
        TeachingAssignment.objects.create(
            offering=offering, user=ta_user, role="ta",
            assigned_by=instructor,
        )
        channel = ChatChannel.objects.create(
            offering=offering, name="general",
            membership_policy="all_students", created_by=instructor,
        )
        # TA (not the primary instructor) can post in the channel.
        c = APIClient(SERVER_NAME=TEST_DOMAIN)
        c.force_authenticate(ta_user)
        r = c.post(f"/api/chat/channels/{channel.id}/messages/",
                   {"body": "TA check-in"}, format="json")
        assert r.status_code == 201, r.content
