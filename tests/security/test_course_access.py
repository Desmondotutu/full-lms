"""
Per-course access enforcement.

The bug this suite exists for: ``COURSE_VIEW`` is granted to every Student
institution-wide, so gating ``/api/modules/?course_id=N`` on that permission
alone let any enrolled student read *any* course's outline, content items,
announcements and gradebook by changing one query parameter. Opening a
course's content requires course membership, which is a different question
from "does your role ever read courses".

Membership is one of (academic.services.course_access):
  * the offering's primary instructor,
  * a ``TeachingAssignment`` row on one of the course's offerings,
  * an active ``Enrollment`` on one of the course's offerings,
  * an institution-wide system role (institution_admin, platform_admin, ...).

Each test asserts both directions — a member gets in, a non-member with the
*same system role* does not — because a test that only checks the denial
passes trivially when the endpoint is simply broken.
"""

import datetime
import uuid

import pytest
from rest_framework.test import APIClient

from academic.services.course_access import (
    CourseAccess,
    accessible_course_ids,
    can_view_course_content,
    course_access,
)
from accounts.models.custom_user import CustomUser
from core_platform.rbac import Permission, has_permission

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "CourseAccess123!"

MODULES_URL = "/api/modules/"
CONTENT_ITEMS_URL = "/api/content-items/"
ANNOUNCEMENTS_URL = "/api/announcements/"


def _user(prefix, role, is_active=True, **extra):
    # create_user() sets is_active itself, so it must be an explicit
    # parameter rather than something folded into **extra.
    return CustomUser.objects.create_user(
        email=f"{prefix}_{uuid.uuid4().hex[:8]}@aviatolms.com",
        password=TEST_PASSWORD,
        first_name=extra.pop("first_name", prefix.title()),
        last_name=extra.pop("last_name", "Tester"),
        role=role,
        is_active=is_active,
        **extra,
    )


def _client(user):
    c = APIClient(SERVER_NAME=TEST_DOMAIN)
    c.force_authenticate(user)
    return c


_SEQ = iter(range(1, 100_000))


def _course(*, instructor=None, banner=None, section="01", shared=None):
    """A full Institution → Term → Course → Offering chain.

    Pass ``shared`` (an earlier result) to build a *second offering of the
    same course and term* — needed to test the one-role-per-course rule,
    which spans a course's sections rather than one offering.
    """
    from academic.models.course import Course, CourseOffering
    from academic.models.institution import AcademicSession, Institution, Term

    if shared is not None:
        n = next(_SEQ)
        offering = CourseOffering.objects.create(
            course=shared["course"],
            term=shared["term"],
            section=section,
            instructor=instructor,
            status="open",
            capacity=30,
        )
        return {**shared, "offering": offering}

    n = next(_SEQ)
    inst = Institution.objects.create(
        name=f"CA Inst {n}",
        short_name=f"CA{n}",
    )
    session = AcademicSession.objects.create(
        institution=inst,
        name="2026",
        start_date=datetime.date(2026, 1, 1),
        end_date=datetime.date(2026, 12, 31),
        is_current=True,
    )
    term = Term.objects.create(
        session=session,
        name=f"Fall {n}",
        code=f"CAT{n}",
        start_date=datetime.date(2026, 9, 1),
        end_date=datetime.date(2026, 12, 20),
        registration_open=datetime.date(2026, 8, 1),
        registration_close=datetime.date(2026, 9, 15),
        add_deadline=datetime.date(2026, 9, 10),
        drop_deadline=datetime.date(2026, 9, 20),
        grade_submission_deadline=datetime.date(2026, 12, 20),
    )
    course = Course.objects.create(
        code=f"CA{n}",
        title=f"Course Access {n}",
        institution=inst,
        credits=3,
    )
    offering = CourseOffering.objects.create(
        course=course,
        term=term,
        section=section,
        instructor=instructor,
        status="open",
        capacity=30,
    )
    if banner:
        offering.banner_image = banner
        offering.banner_alt_text = "Test banner"
        offering.save(update_fields=["banner_image", "banner_alt_text"])
    return {"institution": inst, "term": term, "course": course, "offering": offering}


def _enroll(student, offering, status="active"):
    from academic.models.enrollment import Enrollment

    return Enrollment.objects.create(
        student=student,
        course_offering=offering,
        status=status,
        enrollment_source="test",
    )


def _assign(user, offering, role):
    from academic.models.teaching import TeachingAssignment

    return TeachingAssignment.objects.create(
        offering=offering,
        user=user,
        role=role,
    )


def _module(course, title="Week 1", order=1):
    from academic.models.course import CourseModule

    return CourseModule.objects.create(
        course=course,
        title=title,
        order=order,
        is_published=True,
    )


def _content_item(module, title="Lecture notes", order=1):
    from academic.models.course import ContentItem

    return ContentItem.objects.create(
        module=module,
        title=title,
        content_type="text",
        order=order,
    )


# ═════════════════════════════════════════════════════════════════════
# 1. Service level: who is a member
# ═════════════════════════════════════════════════════════════════════


class TestCourseMembership:
    def test_enrolled_student_is_a_learner(self, db):
        student = _user("ca-student", "student")
        env = _course()
        _enroll(student, env["offering"])
        access = course_access(student, env["course"].id)
        assert access.is_member is True
        assert access.is_learner is True
        assert access.is_staff is False

    def test_unenrolled_student_is_not_a_member(self, db):
        """The core regression: same system role, no enrollment, no access."""
        student = _user("ca-outsider", "student")
        env = _course()
        assert can_view_course_content(student, env["course"].id) is False
        access = course_access(student, env["course"].id)
        assert access.is_member is False
        assert access.is_staff is False

    def test_dropped_enrollment_is_not_membership(self, db):
        student = _user("ca-dropped", "student")
        env = _course()
        _enroll(student, env["offering"], status="dropped")
        assert can_view_course_content(student, env["course"].id) is False

    def test_primary_instructor_is_staff(self, db):
        instructor = _user("ca-instr", "instructor")
        env = _course(instructor=instructor)
        access = course_access(instructor, env["course"].id)
        assert access.is_member is True
        assert access.is_staff is True
        assert Permission.CONTENT_BUILD in access.permissions

    def test_instructor_is_not_staff_for_courses_they_do_not_teach(self, db):
        """A system role never makes someone staff everywhere.

        `instructor` holds COURSE_EDIT institution-wide, which is exactly
        why staff-ness must come from an assignment row rather than from
        scanning the granted permission set.
        """
        instructor = _user("ca-other-instr", "instructor")
        env = _course()
        access = course_access(instructor, env["course"].id)
        assert access.is_staff is False
        assert access.is_member is False

    def test_teaching_assignment_grants_course_role(self, db):
        grader = _user("ca-grader", "student")
        env = _course()
        _assign(grader, env["offering"], "grader")
        access = course_access(grader, env["course"].id)
        assert access.is_member is True
        assert access.is_staff is True
        assert access.course_roles == ("grader",)
        assert Permission.GRADE_MARK in access.permissions
        # A grader cannot edit content — the roles are distinct on purpose.
        assert Permission.CONTENT_BUILD not in access.permissions

    def test_course_role_does_not_follow_to_other_courses(self, db):
        builder = _user("ca-builder", "student")
        mine = _course()
        theirs = _course()
        _assign(builder, mine["offering"], "course_builder")
        assert can_view_course_content(builder, mine["course"].id) is True
        assert can_view_course_content(builder, theirs["course"].id) is False

    def test_institution_admin_does_not_reach_unassigned_course(self, db):
        # Per platform role hierarchy: admins can CREATE courses but do NOT
        # automatically get access to every course's content. Course access
        # (including admin access) requires a course-level assignment.
        admin = _user("ca-admin", "institution_admin")
        env = _course()
        access = course_access(admin, env["course"].id)
        assert access.is_member is False
        assert access.is_staff is False

    def test_transcript_officer_is_member_but_not_staff(self, db):
        """Records authority opens the course without unlocking editing."""
        officer = _user("ca-officer", "transcript_officer")
        env = _course()
        access = course_access(officer, env["course"].id)
        assert access.is_member is True
        assert access.is_staff is False
        assert Permission.COURSE_EDIT not in access.permissions

    def test_inactive_user_is_never_a_member(self, db):
        student = _user("ca-inactive", "student", is_active=False)
        env = _course()
        _enroll(student, env["offering"])
        assert can_view_course_content(student, env["course"].id) is False

    def test_anonymous_user_is_never_a_member(self, db):
        env = _course()
        assert can_view_course_content(None, env["course"].id) is False

    def test_missing_course_id_denies(self, db):
        student = _user("ca-noid", "student")
        assert can_view_course_content(student, 0) is False
        assert can_view_course_content(student, None) is False

    def test_can_requires_membership_not_just_a_grant(self, db):
        """``CourseAccess.can`` is gated on membership.

        A Student's permission set contains COURSE_VIEW (a system grant)
        even when they are not a member, so answering from the set alone
        would re-open the exact hole this module closes.
        """
        outsider = _user("ca-outsider2", "student")
        env = _course()
        access = course_access(outsider, env["course"].id)
        assert Permission.COURSE_VIEW in access.permissions
        assert access.can(Permission.COURSE_VIEW) is False
        assert isinstance(access, CourseAccess)


# ═════════════════════════════════════════════════════════════════
# 2. List scoping
# ═════════════════════════════════════════════════════════════════


class TestAccessibleCourseIds:
    def test_admin_is_restricted_to_assigned_courses(self, db):
        """Admins are now restricted to courses they are assigned to.

        ``None`` means "no filter" (unrestricted) and is NOT the same as ``[]``.
        Conflating them would either hide everything from an admin or, worse,
        show everything to a user with no memberships. But admins no longer
        get unrestricted access — they must be assigned to courses via course
        roles (TeachingAssignment or primary instructor).
        """
        admin = _user("caids-admin", "institution_admin")
        assert accessible_course_ids(admin) == []

    def test_user_with_no_memberships_gets_empty_list(self, db):
        outsider = _user("caids-none", "student")
        _course()
        assert accessible_course_ids(outsider) == []

    def test_lists_exactly_the_membership_courses(self, db):
        student = _user("caids-student", "student")
        mine = _course()
        other = _course()
        _enroll(student, mine["offering"])
        ids = accessible_course_ids(student)
        assert ids == [mine["course"].id]
        assert other["course"].id not in ids

    def test_union_across_enrollment_and_assignment(self, db):
        """A student enrolled in A who is a grader in B sees both."""
        student = _user("caids-union", "student")
        a = _course()
        b = _course()
        c = _course()
        _enroll(student, a["offering"])
        _assign(student, b["offering"], "grader")
        ids = set(accessible_course_ids(student))
        assert ids == {a["course"].id, b["course"].id}
        assert c["course"].id not in ids

    def test_primary_instructor_counts(self, db):
        instructor = _user("caids-instr", "instructor")
        taught = _course(instructor=instructor)
        assert accessible_course_ids(instructor) == [taught["course"].id]


# ═════════════════════════════════════════════════════════════════
# 3. API level: the endpoints actually refuse
# ═════════════════════════════════════════════════════════════════


class TestModuleEndpoint:
    def test_member_reads_course_modules(self, db):
        student = _user("cam-student", "student")
        env = _course()
        _enroll(student, env["offering"])
        _module(env["course"], title="Week 1")
        _module(env["course"], title="Week 2", order=2)
        r = _client(student).get(
            MODULES_URL,
            {"course_id": env["course"].id},
        )
        assert r.status_code == 200, r.content
        assert r.data["count"] == 2

    def test_non_member_is_403_not_empty_200(self, db):
        """A named-but-foreign course must be refused, not silently emptied.

        An empty 200 tells the caller "this course has no content", which is
        a false statement, and lets a client render a page the user has no
        right to see.
        """
        outsider = _user("cam-outsider", "student")
        env = _course()
        _module(env["course"], title="Secret outline")
        r = _client(outsider).get(
            MODULES_URL,
            {"course_id": env["course"].id},
        )
        assert r.status_code == 403, r.content

    def test_unfiltered_list_returns_only_own_courses(self, db):
        student = _user("cam-list", "student")
        mine = _course()
        theirs = _course()
        _enroll(student, mine["offering"])
        _module(mine["course"], title="Mine")
        _module(theirs["course"], title="Theirs")
        r = _client(student).get(MODULES_URL)
        assert r.status_code == 200, r.content
        titles = {m["title"] for m in r.data["results"]}
        assert titles == {"Mine"}

    def test_retrieve_foreign_module_is_invisible(self, db):
        """Direct-by-pk access to a foreign module is refused.

        This is a 404 rather than the 403 a ``?course_id=`` list gets, and
        that difference is deliberate: the queryset scoping has already
        dropped the row, so DRF never finds it. A 404 is the *stronger*
        answer here — it does not confirm the module exists, so probing
        ``/api/modules/1..N`` cannot enumerate another course's outline.
        The 403 on the list path is the one that matters for the UI, because
        that is the request the course page makes.
        """
        outsider = _user("cam-get", "student")
        env = _course()
        mod = _module(env["course"])
        r = _client(outsider).get(f"{MODULES_URL}{mod.id}/")
        assert r.status_code in (403, 404), r.content
        assert r.status_code != 200

    def test_instructor_cannot_write_a_course_they_do_not_teach(self, db):
        instructor = _user("cam-writer", "instructor")
        env = _course()
        r = _client(instructor).post(
            MODULES_URL,
            {"course": env["course"].id, "title": "Injected", "order": 1},
            format="json",
        )
        assert r.status_code in (403,), r.content
        from academic.models.course import CourseModule

        assert not CourseModule.objects.filter(
            course=env["course"],
            title="Injected",
        ).exists()


class TestContentItemEndpoint:
    def test_member_reads_items(self, db):
        student = _user("cai-student", "student")
        env = _course()
        _enroll(student, env["offering"])
        mod = _module(env["course"])
        _content_item(mod, title="Lecture 1")
        r = _client(student).get(
            CONTENT_ITEMS_URL,
            {"module_id": mod.id},
        )
        assert r.status_code == 200, r.content
        assert r.data["count"] == 1

    def test_non_member_is_403(self, db):
        outsider = _user("cai-outsider", "student")
        env = _course()
        mod = _module(env["course"])
        _content_item(mod)
        r = _client(outsider).get(
            CONTENT_ITEMS_URL,
            {"module_id": mod.id},
        )
        assert r.status_code == 403, r.content


class TestAnnouncementEndpoint:
    def _announce(self, env, title, **kw):
        from academic.models.announcement import Announcement

        # tenant_wide defaults to True on the model, which would silently
        # make every course announcement a campus one. Course news says so.
        kw.setdefault("tenant_wide", False)
        return Announcement.objects.create(
            course_offering=env["offering"],
            title=title,
            body="body",
            is_published=True,
            **kw,
        )

    def test_member_sees_course_announcement(self, db):
        student = _user("caa-student", "student")
        env = _course()
        _enroll(student, env["offering"])
        self._announce(env, "Exam moved")
        r = _client(student).get(
            ANNOUNCEMENTS_URL,
            {"offering_id": env["offering"].id},
        )
        assert r.status_code == 200, r.content
        assert r.data["count"] == 1

    def test_non_member_is_403_on_offering_query(self, db):
        outsider = _user("caa-outsider", "student")
        env = _course()
        self._announce(env, "Private news")
        r = _client(outsider).get(
            ANNOUNCEMENTS_URL,
            {"offering_id": env["offering"].id},
        )
        assert r.status_code == 403, r.content

    def test_unfiltered_list_hides_foreign_course_news(self, db):
        student = _user("caa-list", "student")
        mine = _course()
        theirs = _course()
        _enroll(student, mine["offering"])
        self._announce(mine, "My course")
        self._announce(theirs, "Their course")
        r = _client(student).get(ANNOUNCEMENTS_URL, {"scope": "course"})
        assert r.status_code == 200, r.content
        titles = {a["title"] for a in r.data["results"]}
        assert titles == {"My course"}

    def test_tenant_wide_announcement_survives_scoping(self, db):
        """Not course-scoped, so membership filtering must not drop it."""
        student = _user("caa-tenant", "student")
        env = _course()
        self._announce(env, "Campus closed Friday", tenant_wide=True)
        r = _client(student).get(ANNOUNCEMENTS_URL, {"scope": "tenant"})
        assert r.status_code == 200, r.content
        assert r.data["count"] == 1


class TestScoringGridScope:
    """The students × components matrix is a class-wide education record.

    ASSESSMENT_VIEW is held by every student, so the grid endpoint used to
    return the whole class's grades to any student who named an offering id.
    A learner now gets their own row; only course staff get the class.
    """

    @pytest.fixture
    def env(self, db):
        from decimal import Decimal

        from academic.models.gradebook import AssessmentComponent, ScoreEntry

        teacher = _user("cag-teacher", "instructor")
        learner = _user("cag-learner", "student")
        mate = _user("cag-mate", "student")
        outsider = _user("cag-outsider", "student")
        course = _course(instructor=teacher)
        _enroll(learner, course["offering"])
        _enroll(mate, course["offering"])
        comp = AssessmentComponent.objects.create(
            course_offering=course["offering"],
            name="Quiz 1",
            max_score=Decimal("10.00"),
            weight=Decimal("100.00"),
            order=1,
        )
        ScoreEntry.objects.create(
            student=learner,
            component=comp,
            earned_score=Decimal("9.00"),
            status="graded",
        )
        ScoreEntry.objects.create(
            student=mate,
            component=comp,
            earned_score=Decimal("4.00"),
            status="graded",
        )
        return {
            **course,
            "teacher": teacher,
            "learner": learner,
            "mate": mate,
            "outsider": outsider,
        }

    def _grid(self, user, offering_id):
        return _client(user).get(
            "/api/score-entries/scoring_grid/",
            {"offering_id": offering_id},
        )

    def test_instructor_sees_the_class(self, env):
        r = self._grid(env["teacher"], env["offering"].id)
        assert r.status_code == 200, r.content
        assert {s["id"] for s in r.data["students"]} == {
            env["learner"].id,
            env["mate"].id,
        }

    def test_student_sees_only_their_own_row(self, env):
        r = self._grid(env["learner"], env["offering"].id)
        assert r.status_code == 200, r.content
        rows = r.data["students"]
        assert [s["id"] for s in rows] == [
            env["learner"].id
        ], "a learner must not receive classmates' grades"
        # Their own score is still there.
        assert rows[0]["scores"][0]["earned_score"] == "9.00"

    def test_non_member_is_403(self, env):
        r = self._grid(env["outsider"], env["offering"].id)
        assert r.status_code == 403, r.content

    def test_institution_admin_does_not_see_unassigned_class(self, env):
        # Per platform role hierarchy, admins do NOT automatically get
        # access to course content. They must be assigned via course roles.
        admin = _user("cag-admin", "institution_admin")
        r = self._grid(admin, env["offering"].id)
        assert r.status_code == 403, r.content


# ═════════════════════════════════════════════════════════════
# 4. The two layers stay separate
# ═════════════════════════════════════════════════════════════


class TestSystemAndCourseLayersAreSeparate:
    """A system role is not a course role and neither implies the other.

    `user_admin` may create and manage people but reaches no course it is
    not enrolled in. A `student` may be CS201's instructor and thereby edit
    CS201's content while still seeing no admin panel and no other course.
    """

    def test_user_admin_cannot_reach_an_unrelated_course(self, db):
        user_admin = _user("cl-uadmin", "user_admin")
        env = _course()
        _module(env["course"], title="Hidden from user_admin")
        assert can_view_course_content(user_admin, env["course"].id) is False
        r = _client(user_admin).get(
            MODULES_URL,
            {"course_id": env["course"].id},
        )
        assert r.status_code == 403, r.content

    def test_user_admin_keeps_system_user_authority(self, db):
        """Blocking the course layer must not cost the system layer."""
        user_admin = _user("cl-uadmin2", "user_admin")
        assert has_permission(user_admin, Permission.TENANT_MANAGE_USERS) is True
        assert has_permission(user_admin, Permission.COURSE_CREATE) is False

    def test_student_who_is_course_instructor_edits_only_that_course(self, db):
        from academic.models.teaching import TeachingAssignment

        student = _user("cl-student-instr", "student")
        mine = _course()
        theirs = _course()
        _assign(student, mine["offering"], "instructor")

        # Course layer: full authoring in their own course.
        assert course_access(student, mine["course"].id).is_staff is True
        # ...and nothing in someone else's.
        assert can_view_course_content(student, theirs["course"].id) is False

        # The system layer is untouched: still a student, so no admin panel.
        assert student.role == "student"
        assert has_permission(student, Permission.TENANT_MANAGE) is False
        assert has_permission(student, Permission.TENANT_MANAGE_USERS) is False
        assert has_permission(student, Permission.COURSE_DELETE) is False

        # Write to their own course succeeds...
        r = _client(student).post(
            MODULES_URL,
            {"course": mine["course"].id, "title": "My module", "order": 1},
            format="json",
        )
        assert r.status_code == 201, r.content
        # ...and to another course is refused.
        r2 = _client(student).post(
            MODULES_URL,
            {"course": theirs["course"].id, "title": "Not mine", "order": 1},
            format="json",
        )
        assert r2.status_code == 403, r2.content
        assert TeachingAssignment.objects.filter(user=student).count() == 1

    def test_course_role_does_not_unlock_system_pages(self, db):
        """Being staff of a course grants zero institution-wide authority."""
        builder = _user("cl-builder-only", "student")
        env = _course()
        _assign(builder, env["offering"], "course_builder")
        for perm in [
            Permission.TENANT_MANAGE,
            Permission.TENANT_MANAGE_USERS,
            Permission.TENANT_VIEW_USERS,
            Permission.PLATFORM_MANAGE,
            Permission.AUDIT_VIEW,
            Permission.FEATURE_FLAGS_MANAGE,
            Permission.AI_PROVIDERS_MANAGE,
            Permission.TRANSCRIPT_GENERATE,
        ]:
            assert (
                has_permission(builder, perm) is False
            ), f"a course-level role leaked {perm.value} into the system layer"


# ═════════════════════════════════════════════════════════════
# 5. One course role per course
# ═════════════════════════════════════════════════════════════


class TestOneCourseRolePerCourse:
    def test_second_role_in_same_course_is_rejected(self, db):
        from django.core.exceptions import ValidationError

        from academic.models.teaching import TeachingAssignment

        user = _user("role-two", "student")
        env = _course()
        _assign(user, env["offering"], "grader")

        row = TeachingAssignment(offering=env["offering"], user=user, role="ta")
        with pytest.raises(ValidationError, match="one course role"):
            row.clean()

    def test_conflict_spans_offerings_of_the_same_course(self, db):
        """The rule is per *course*, not per offering.

        A course can run several sections; holding "Grader" in one and
        "Course Builder" in another gives two answers to "what are you in
        this course", which the roster and the course view then disagree on.
        """
        from django.core.exceptions import ValidationError

        from academic.models.teaching import TeachingAssignment

        user = _user("role-span", "student")
        env = _course()
        second = _course(section="02", shared=env)
        _assign(user, env["offering"], "grader")

        row = TeachingAssignment(
            offering=second["offering"],
            user=user,
            role="course_builder",
        )
        with pytest.raises(ValidationError, match="one course role"):
            row.clean()

    def test_same_role_in_two_courses_is_allowed(self, db):
        from academic.models.teaching import TeachingAssignment

        user = _user("role-two-courses", "student")
        a = _course()
        b = _course()
        _assign(user, a["offering"], "grader")
        # No exception: a different course is a different role slot.
        row = TeachingAssignment(offering=b["offering"], user=user, role="ta")
        row.clean()
        row.save()
        assert TeachingAssignment.objects.filter(user=user).count() == 2

    def test_re_assigning_the_same_role_is_not_a_conflict(self, db):
        user = _user("role-same", "student")
        env = _course()
        first = _assign(user, env["offering"], "grader")
        # Updating an existing row must not collide with itself.
        first.clean()


# ═════════════════════════════════════════════════════════════
# 6. Catalogue authority
# ═════════════════════════════════════════════════════════════


class TestCatalogueAuthority:
    def test_only_catalogue_roles_may_create_courses(self, db):
        from academic.services.course_access import can_create_courses

        creator_roles = [
            "platform_admin",
            "institution_admin",
            "course_admin",
            "training_coordinator",
        ]
        for role in creator_roles:
            user = _user(f"cc-{role}", role)
            assert can_create_courses(user) is True, f"{role} should create"
        for role in [
            "instructor",
            "student",
            "user_admin",
            "guest",
            "transcript_officer",
            "compliance_officer",
            "chief_flight_instructor",
            "examiner",
        ]:
            user = _user(f"cc-{role}", role)
            assert can_create_courses(user) is False, f"{role} should not create"

    def test_only_catalogue_roles_may_delete_courses(self, db):
        from academic.services.course_access import can_delete_courses

        for role in ["platform_admin", "institution_admin", "course_admin"]:
            assert can_delete_courses(_user(f"cd-{role}", role)) is True
        # training_coordinator creates but is not given delete: the two are
        # separately granted so a role cannot cascade-delete a course it
        # was only allowed to add.
        for role in [
            "training_coordinator",
            "instructor",
            "student",
            "chief_flight_instructor",
            "user_admin",
        ]:
            assert can_delete_courses(_user(f"cd-{role}", role)) is False

    def test_course_staff_cannot_delete_their_course(self, db):
        """A course's own instructor may empty it of content, not delete it."""
        teacher = _user("cd-teacher", "instructor")
        env = _course(instructor=teacher)
        r = _client(teacher).delete(f"/api/courses/{env['course'].id}/")
        assert r.status_code == 403, r.content
        assert b"not the course" in r.content or b"administrator" in r.content
        env["course"].refresh_from_db()
        assert env["course"].is_active is not None

    def test_course_staff_can_delete_module_content(self, db):
        """The other half of the rule: content deletion stays with staff."""
        teacher = _user("cd-modteacher", "instructor")
        env = _course(instructor=teacher)
        mod = _module(env["course"])
        r = _client(teacher).delete(f"/api/modules/{mod.id}/")
        assert r.status_code in (200, 204), r.content
        from academic.models.course import CourseModule

        assert not CourseModule.objects.filter(id=mod.id).exists()

    def test_instructor_create_is_denied_at_the_endpoint(self, db):
        instructor = _user("ci-api", "instructor")
        env = _course()
        r = _client(instructor).post(
            "/api/courses/",
            {
                "institution": env["institution"].id,
                "code": "NEW1",
                "title": "New course",
                "credits": 3,
            },
            format="json",
        )
        assert r.status_code == 403, r.content

    def test_tenant_flag_reopens_instructor_creation(self, db):
        """allow_instructor_course_creation is an explicit admin opt-in."""
        from types import SimpleNamespace

        from academic.services.course_access import can_create_courses

        instructor = _user("ci-flag", "instructor")
        # Single-app install: there is no Tenant model. The service reads the
        # flag through ``getattr(tenant, ...)``, so a stand-in carries it.
        tenant = SimpleNamespace(allow_instructor_course_creation=True)
        try:
            assert can_create_courses(instructor, tenant) is True
            # Deleting is still refused: the flag grants creation only.
            from academic.services.course_access import can_delete_courses

            assert can_delete_courses(instructor) is False
        finally:
            tenant.allow_instructor_course_creation = False
