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
def institution_admin(db):
    return _user("copyadmin", "institution_admin", is_staff=True)


@pytest.fixture
def ta_user(db):
    return _user("copyta", "instructor")


@pytest.fixture
def setup(db, instructor):
    """Institution/session/term/course/offering + a second term."""
    from academic.models.course import Course, CourseOffering
    from academic.models.institution import AcademicSession, Institution, Term

    suffix = uuid.uuid4().hex[:6]
    inst = Institution.objects.create(name=f"Copy Inst {suffix}", short_name=f"CP{suffix}")
    session = AcademicSession.objects.create(
        institution=inst,
        name="2026",
        start_date=date(2026, 1, 1),
        end_date=date(2026, 12, 31),
        is_current=True,
    )
    term1 = Term.objects.create(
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
    term2 = Term.objects.create(
        session=session,
        name="Spring 2027",
        code=f"S27{suffix}",
        start_date=date(2027, 1, 10),
        end_date=date(2027, 5, 20),
        registration_open=date(2026, 11, 1),
        registration_close=date(2027, 1, 25),
        add_deadline=date(2027, 1, 20),
        drop_deadline=date(2027, 2, 1),
        grade_submission_deadline=date(2027, 5, 20),
    )
    course = Course.objects.create(
        code=f"COPY{suffix}",
        title="Copy Testing",
        institution=inst,
        credits=3,
    )
    offering = CourseOffering.objects.create(
        course=course,
        term=term1,
        section="01",
        instructor=instructor,
        status="open",
        capacity=25,
    )
    return {
        "institution": inst,
        "session": session,
        "term1": term1,
        "term2": term2,
        "course": course,
        "offering": offering,
        "instructor": instructor,
    }


def _client(user):
    c = APIClient(SERVER_NAME=TEST_DOMAIN)
    c.force_authenticate(user)
    return c


# ── Course copy ──────────────────────────────────────────────────────────────


class TestCourseCopy:
    def test_instructor_copies_offering_to_new_term(self, instructor, setup):
        from decimal import Decimal

        from academic.models import (
            AssessmentComponent,
            ContentItem,
            CourseModule,
        )

        course = setup["course"]
        m1 = CourseModule.objects.create(
            course=course,
            title="Week 1",
            order=1,
            is_published=True,
        )
        ContentItem.objects.create(
            module=m1,
            title="Intro reading",
            content_type="rich_text",
            body="<p>Hello</p>",
            order=1,
            is_published=True,
        )
        AssessmentComponent.objects.create(
            course_offering=setup["offering"],
            name="Quiz 1",
            max_score=Decimal("20"),
            weight=Decimal("30"),
            order=1,
        )

        r = _client(instructor).post(
            COPY_URL,
            {
                "source_offering": setup["offering"].id,
                "target_term": setup["term2"].id,
                "section": "01",
            },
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
            ContentItem,
            Course,
            CourseModule,
            CourseOffering,
        )

        course = setup["course"]
        m1 = CourseModule.objects.create(
            course=course,
            title="Unit 1",
            order=1,
            is_published=True,
        )
        ContentItem.objects.create(
            module=m1,
            title="Reading",
            content_type="rich_text",
            body="<p>x</p>",
            order=1,
            is_published=True,
        )
        target_course = Course.objects.create(
            code=f"CPCOPY{uuid.uuid4().hex[:6]}",
            title="Copy Target",
            institution=setup["institution"],
            credits=3,
        )
        # A cross-course copy writes modules into the *destination*, so the
        # caller must have standing there too — teaching the source is not a
        # licence to rewrite somebody else's course.
        CourseOffering.objects.create(
            course=target_course,
            term=setup["term1"],
            section="01",
            instructor=instructor,
            status="open",
            capacity=20,
        )
        r = _client(instructor).post(
            COPY_URL,
            {
                "source_offering": setup["offering"].id,
                "target_term": setup["term2"].id,
                "target_course": target_course.id,
                "section": "01",
            },
            format="json",
        )
        assert r.status_code == 201, r.content
        assert r.data["modules_copied"] == 1
        assert r.data["content_items_copied"] == 1
        # Copied modules start unpublished on the target course.
        assert list(target_course.modules.values_list("is_published", flat=True)) == [False]

    def test_copy_into_foreign_course_rejected(self, instructor, setup):
        """You may not duplicate content into a course you do not belong to.

        This is the rule "instructors edit *their* course's content" seen from
        the destination side: the copy endpoint would otherwise be a write
        primitive against any course in the institution, reachable simply by
        naming its id in `target_course`.
        """
        from academic.models import Course

        foreign = Course.objects.create(
            code="CPCOPY" + uuid.uuid4().hex[:6],
            title="Not My Course",
            institution=setup["institution"],
            credits=3,
        )
        r = _client(instructor).post(
            COPY_URL,
            {
                "source_offering": setup["offering"].id,
                "target_term": setup["term2"].id,
                "target_course": foreign.id,
                "section": "01",
            },
            format="json",
        )
        assert r.status_code == 403, r.content
        assert foreign.modules.count() == 0

    def test_copying_a_section_is_not_creating_a_course(self, instructor, setup):
        """A course's teachers roll sections over; they do not own the catalogue.

        The role realignment removed COURSE_CREATE from `instructor`, which is
        correct for POST /api/courses/ (that adds a row to the catalogue) but
        must not break term rollover, which only adds a section to a Course
        that already exists. If the copy endpoint were gated on COURSE_CREATE
        this would be a 403.
        """
        from core_platform.rbac import Permission, has_permission

        assert not has_permission(instructor, Permission.COURSE_CREATE)
        r = _client(instructor).post(
            COPY_URL,
            {
                "source_offering": setup["offering"].id,
                "target_term": setup["term2"].id,
                "section": "02",
            },
            format="json",
        )
        assert r.status_code == 201, r.content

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
            {"source_offering": setup["offering"].id, "target_term": setup["term2"].id},
            format="json",
        )
        assert r.status_code == 403

    def test_non_staff_instructor_cannot_copy_someone_elses_offering(
        self,
        setup,
        db,
    ):
        other = _user("otherinstructor", "instructor")
        r = _client(other).post(
            COPY_URL,
            {"source_offering": setup["offering"].id, "target_term": setup["term2"].id},
            format="json",
        )
        assert r.status_code == 403


# ── Teaching assignments ─────────────────────────────────────────────────────


class TestTeachingAssignments:
    def test_admin_assigns_ta_to_offering(self, institution_admin, setup, ta_user):
        r = _client(institution_admin).post(
            TA_URL,
            {"offering": setup["offering"].id, "user": ta_user.id, "role": "ta"},
            format="json",
        )
        assert r.status_code == 201, r.content
        assert r.data["role"] == "ta"

    def test_duplicate_assignment_rejected(self, institution_admin, setup, ta_user):
        c = _client(institution_admin)
        payload = {"offering": setup["offering"].id, "user": ta_user.id, "role": "ta"}
        assert c.post(TA_URL, payload, format="json").status_code == 201
        r2 = c.post(TA_URL, {**payload, "role": "examiner"}, format="json")
        assert r2.status_code == 400  # one role per user per offering

    def test_student_can_hold_a_course_role(self, institution_admin, setup):
        """A Student system role is not a Student *course* role.

        The two layers are deliberately separate: the person who is a student
        in the institution can be the TA — or the instructor of record — of
        one course. Refusing that here would make the case the course-role
        layer exists for unrepresentable through the API.
        """
        student = _user("tastudent", "student")
        r = _client(institution_admin).post(
            TA_URL,
            {"offering": setup["offering"].id, "user": student.id, "role": "ta"},
            format="json",
        )
        assert r.status_code == 201, r.content
        assert r.data["role"] == "ta"

        # ...and the grant has to actually take effect, not just be stored.
        from academic.services.course_access import course_access
        from core_platform.rbac import Permission

        access = course_access(student, setup["course"].id)
        assert access.is_staff is True
        assert access.can(Permission.GRADE_MARK) is True
        # A student TA grades; editing content belongs to other roles.
        assert "instructor" not in access.course_roles

    def test_one_course_role_per_course_across_sections(
        self,
        institution_admin,
        setup,
        ta_user,
    ):
        """One course role per user per *course*, not per section.

        Holding "Grader" in section 01 and "Course Builder" in section 02 of
        the same course gives three different answers to "what are you in
        this course", and the course view, the roster and the audit trail each
        have to pick one. Changing the role is fine; adding a second is not.
        """
        from academic.models import CourseOffering

        c = _client(institution_admin)
        section2 = CourseOffering.objects.create(
            course=setup["course"],
            term=setup["term1"],
            section="02",
            instructor=setup["instructor"],
            status="open",
            capacity=20,
        )
        first = c.post(
            TA_URL,
            {"offering": setup["offering"].id, "user": ta_user.id, "role": "grader"},
            format="json",
        )
        assert first.status_code == 201, first.content

        r = c.post(
            TA_URL,
            {"offering": section2.id, "user": ta_user.id, "role": "course_builder"},
            format="json",
        )
        assert r.status_code == 400, r.content
        assert "one course role" in str(r.data).lower()

        # Same role in a second section is the same course role — allowed.
        r2 = c.post(
            TA_URL,
            {"offering": section2.id, "user": ta_user.id, "role": "grader"},
            format="json",
        )
        assert r2.status_code == 201, r2.content

    def test_a_course_role_does_not_open_other_courses(
        self,
        institution_admin,
        setup,
        ta_user,
    ):
        """Being staff in course A says nothing about course B.

        The system-layer check (`has_permission`) and the course-layer check
        (`course_access().can()`) disagree by design here: `ta_user` holds
        COURSE_EDIT institution-wide as an `instructor`, yet a TA row in one
        course must not make them staff in a course they were never assigned
        to. This is why content writes go through `require_course_perm`.
        """
        from academic.models import Course, CourseOffering
        from academic.services.course_access import course_access
        from core_platform.rbac import Permission

        foreign = Course.objects.create(
            code=f"FGN{uuid.uuid4().hex[:6]}",
            title="Foreign",
            institution=setup["institution"],
            credits=3,
        )
        CourseOffering.objects.create(
            course=foreign,
            term=setup["term1"],
            section="01",
            instructor=setup["instructor"],
            status="open",
            capacity=10,
        )
        c = _client(institution_admin)
        r = c.post(
            TA_URL,
            {"offering": setup["offering"].id, "user": ta_user.id, "role": "ta"},
            format="json",
        )
        assert r.status_code == 201, r.content

        access_here = course_access(ta_user, setup["course"].id)
        assert access_here.can(Permission.CONTENT_BUILD) is True

        # A course they were never assigned to: not a member, so `can()` is
        # False even though COURSE_EDIT sits in their system grant set.
        access_there = course_access(ta_user, foreign.id)
        assert access_there.is_member is False
        assert Permission.COURSE_EDIT in access_there.permissions
        assert access_there.can(Permission.COURSE_EDIT) is False

    def test_primary_instructor_duplicate_guard(self, instructor, setup):
        # The offering's primary instructor can't get an explicit instructor row.
        r = _client(instructor).post(
            TA_URL,
            {"offering": setup["offering"].id, "user": instructor.id, "role": "instructor"},
            format="json",
        )
        assert r.status_code == 400

    def test_unauthorized_user_cannot_assign(self, setup, ta_user):
        outsider = _user("taoutsider", "instructor")
        r = _client(outsider).post(
            TA_URL,
            {"offering": setup["offering"].id, "user": ta_user.id, "role": "ta"},
            format="json",
        )
        assert r.status_code == 403

    def test_ta_can_moderate_chat_via_assignment(
        self,
        institution_admin,
        setup,
        ta_user,
        instructor,
    ):
        """TG-6.3 ↔ TG-6.1 integration: assigned TAs moderate chat."""
        from academic.models import ChatChannel

        offering = setup["offering"]
        from academic.models import TeachingAssignment

        TeachingAssignment.objects.create(
            offering=offering,
            user=ta_user,
            role="ta",
            assigned_by=instructor,
        )
        channel = ChatChannel.objects.create(
            offering=offering,
            name="general",
            membership_policy="all_students",
            created_by=instructor,
        )
        # TA (not the primary instructor) can post in the channel.
        c = APIClient(SERVER_NAME=TEST_DOMAIN)
        c.force_authenticate(ta_user)
        r = c.post(
            f"/api/chat/channels/{channel.id}/messages/", {"body": "TA check-in"}, format="json"
        )
        assert r.status_code == 201, r.content
