"""
Course Map Service Tests (UTOP §7)

Tests the CourseMapService computing module-level covered/remaining status
from ContentProgress + Gradebook records. Each D5 option is tested so the
ruling can be applied by configuration, not by a rewrite.

Acceptance criteria from UTOP §7.2:
- A course with no modules shows an empty map, never a fake one.
- A module is never marked covered on the basis of enrollment alone.
- Module status changes only when its underlying completion record changes.
"""
from decimal import Decimal

import pytest
from django.utils import timezone

from academic.models import (
    Institution, Department, AcademicSession, Term,
    Course, CourseOffering, Enrollment,
    CourseModule, ContentItem,
    AssessmentComponent, ScoreEntry,
)
from academic.models.content_delivery import ContentProgress
from academic.services.course_map_service import (
    CourseMapService,
    D5_OPTION_A,
    D5_OPTION_B,
    D5_OPTION_C,
    DEFAULT_COVERED_RULE,
)


# ── Fixtures ────────────────────────────────────────────────────────────────

@pytest.fixture
def course_data(db):
    """Base reference data for course map tests."""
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
        code="AVN101", title="Aviation Fundamentals", credits=3, level="undergraduate",
    )
    offering = CourseOffering.objects.create(
        course=course, term=term, section="A1", capacity=30, status="open",
    )
    return {
        "institution": inst, "department": dept, "session": session,
        "term": term, "course": course, "offering": offering,
    }


@pytest.fixture
def student(db):
    from django.contrib.auth import get_user_model
    User = get_user_model()
    return User.objects.create(
        email="student@test.com", first_name="Alice", last_name="Learner",
        role="student", is_active=True,
    )


@pytest.fixture
def instructor(db):
    from django.contrib.auth import get_user_model
    User = get_user_model()
    return User.objects.create(
        email="instructor@test.com", first_name="Prof", last_name="Teacher",
        role="instructor", is_active=True,
    )


@pytest.fixture
def enrolled(course_data, student, db):
    return Enrollment.objects.create(
        student=student, course_offering=course_data["offering"],
        status="active", enrollment_source="test",
    )


@pytest.fixture
def modules(course_data, db):
    """Two modules: M1 (2 content items) and M2 (2 content items + 1 graded)."""
    m1 = CourseModule.objects.create(
        course=course_data["course"], title="Module 1", order=1, is_published=True,
    )
    m2 = CourseModule.objects.create(
        course=course_data["course"], title="Module 2", order=2, is_published=True,
    )
    i1 = ContentItem.objects.create(
        module=m1, title="M1 Reading", content_type="rich_text",
        order=1, is_published=True, body="<p>Reading</p>",
    )
    i2 = ContentItem.objects.create(
        module=m1, title="M1 Video", content_type="video_embed",
        order=2, is_published=True, video_url="https://example.com/v",
    )
    i3 = ContentItem.objects.create(
        module=m2, title="M2 Reading", content_type="rich_text",
        order=1, is_published=True, body="<p>Reading 2</p>",
    )
    i4 = ContentItem.objects.create(
        module=m2, title="M2 Quiz", content_type="activity",
        order=2, is_published=True, activity_reference="quiz-1",
    )
    comp = AssessmentComponent.objects.create(
        course_offering=course_data["offering"], name="M2 Quiz",
        max_score=Decimal("100"), weight=Decimal("50"), order=1,
    )
    return {"m1": m1, "m2": m2, "i1": i1, "i2": i2, "i3": i3, "i4": i4, "comp": comp}


# ── Empty map (§7.2 acceptance 1) ──────────────────────────────────────────

@pytest.mark.django_db
class TestEmptyMap:
    def test_course_with_no_modules_returns_empty_map(self, course_data, student, enrolled):
        """A course with no modules shows an empty map, never a fake one."""
        service = CourseMapService()
        result = service.for_student(course_data["course"], student)
        assert result["modules"] == []
        assert result["summary"] == {"covered": 0, "remaining": 0, "total": 0}

    def test_unenrolled_user_gets_empty_map(self, course_data, db):
        from django.contrib.auth import get_user_model
        User = get_user_model()
        stranger = User.objects.create(
            email="stranger@test.com", first_name="No", last_name="Enrollment",
            role="student", is_active=True,
        )
        service = CourseMapService()
        result = service.for_student(course_data["course"], stranger)
        assert result["modules"] == []
        assert result["summary"]["total"] == 0


# ── D5 Option A (proposal): content completed + graded submitted ──────────

@pytest.mark.django_db
class TestOptionA:
    def test_module_not_covered_on_enrollment_alone(self, course_data, student, enrolled, modules):
        """A module is never marked covered on the basis of enrollment alone."""
        service = CourseMapService(covered_rule=D5_OPTION_A)
        result = service.for_student(course_data["course"], student)
        statuses = {m["title"]: m["status"] for m in result["modules"]}
        assert statuses["Module 1"] == "remaining"
        assert statuses["Module 2"] == "remaining"

    def test_module_covered_when_content_completed_no_graded(self, course_data, student, enrolled, modules):
        """Module 1 has no graded item — completing its content covers it."""
        ContentProgress.objects.create(
            enrollment=enrolled, content_item=modules["i1"], completed_at=timezone.now(),
        )
        ContentProgress.objects.create(
            enrollment=enrolled, content_item=modules["i2"], completed_at=timezone.now(),
        )
        service = CourseMapService(covered_rule=D5_OPTION_A)
        result = service.for_student(course_data["course"], student)
        statuses = {m["title"]: m["status"] for m in result["modules"]}
        assert statuses["Module 1"] == "covered"
        assert statuses["Module 2"] == "remaining"

    def test_module_with_graded_item_requires_submission(self, course_data, student, enrolled, modules):
        """Module 2 has a graded item — content completion alone is not enough."""
        ContentProgress.objects.create(
            enrollment=enrolled, content_item=modules["i3"], completed_at=timezone.now(),
        )
        ContentProgress.objects.create(
            enrollment=enrolled, content_item=modules["i4"], completed_at=timezone.now(),
        )
        # No ScoreEntry — module should remain "remaining"
        service = CourseMapService(covered_rule=D5_OPTION_A)
        result = service.for_student(course_data["course"], student)
        statuses = {m["title"]: m["status"] for m in result["modules"]}
        assert statuses["Module 2"] == "remaining"
        # The remaining work should name the missing submission
        m2 = next(m for m in result["modules"] if m["title"] == "Module 2")
        assert m2["remaining_work"]  # something remains

    def test_module_covered_with_graded_item_submitted(self, course_data, student, enrolled, modules):
        """Module 2 is covered when content is complete and the quiz is submitted."""
        ContentProgress.objects.create(
            enrollment=enrolled, content_item=modules["i3"], completed_at=timezone.now(),
        )
        ContentProgress.objects.create(
            enrollment=enrolled, content_item=modules["i4"], completed_at=timezone.now(),
        )
        ScoreEntry.objects.create(
            student=student, component=modules["comp"],
            earned_score=Decimal("65"), status="graded",
        )
        service = CourseMapService(covered_rule=D5_OPTION_A)
        result = service.for_student(course_data["course"], student)
        statuses = {m["title"]: m["status"] for m in result["modules"]}
        assert statuses["Module 2"] == "covered"


# ── D5 Option B: content-viewed only ───────────────────────────────────────

@pytest.mark.django_db
class TestOptionB:
    def test_started_content_covers_under_option_b(self, course_data, student, enrolled, modules):
        """Under Option B, merely started content counts as covered."""
        ContentProgress.objects.create(
            enrollment=enrolled, content_item=modules["i1"], started_at=timezone.now(),
        )
        ContentProgress.objects.create(
            enrollment=enrolled, content_item=modules["i2"], started_at=timezone.now(),
        )
        service = CourseMapService(covered_rule=D5_OPTION_B)
        result = service.for_student(course_data["course"], student)
        statuses = {m["title"]: m["status"] for m in result["modules"]}
        assert statuses["Module 1"] == "covered"

    def test_graded_item_not_required_under_option_b(self, course_data, student, enrolled, modules):
        """Under Option B, Module 2 is covered without any submission."""
        ContentProgress.objects.create(
            enrollment=enrolled, content_item=modules["i3"], started_at=timezone.now(),
        )
        ContentProgress.objects.create(
            enrollment=enrolled, content_item=modules["i4"], started_at=timezone.now(),
        )
        service = CourseMapService(covered_rule=D5_OPTION_B)
        result = service.for_student(course_data["course"], student)
        statuses = {m["title"]: m["status"] for m in result["modules"]}
        assert statuses["Module 2"] == "covered"


# ── D5 Option C: content completed + graded passed ────────────────────────

@pytest.mark.django_db
class TestOptionC:
    def test_failing_score_does_not_cover_under_option_c(self, course_data, student, enrolled, modules):
        """Under Option C, a failing score does not cover the module."""
        ContentProgress.objects.create(
            enrollment=enrolled, content_item=modules["i3"], completed_at=timezone.now(),
        )
        ContentProgress.objects.create(
            enrollment=enrolled, content_item=modules["i4"], completed_at=timezone.now(),
        )
        ScoreEntry.objects.create(
            student=student, component=modules["comp"],
            earned_score=Decimal("50"), status="graded",  # 50% < 70% pass mark
        )
        service = CourseMapService(covered_rule=D5_OPTION_C)
        result = service.for_student(course_data["course"], student)
        statuses = {m["title"]: m["status"] for m in result["modules"]}
        assert statuses["Module 2"] == "remaining"

    def test_passing_score_covers_under_option_c(self, course_data, student, enrolled, modules):
        """Under Option C, a passing score (>= 70%) covers the module."""
        ContentProgress.objects.create(
            enrollment=enrolled, content_item=modules["i3"], completed_at=timezone.now(),
        )
        ContentProgress.objects.create(
            enrollment=enrolled, content_item=modules["i4"], completed_at=timezone.now(),
        )
        ScoreEntry.objects.create(
            student=student, component=modules["comp"],
            earned_score=Decimal("85"), status="graded",  # 85% >= 70%
        )
        service = CourseMapService(covered_rule=D5_OPTION_C)
        result = service.for_student(course_data["course"], student)
        statuses = {m["title"]: m["status"] for m in result["modules"]}
        assert statuses["Module 2"] == "covered"


# ── Instructor + cohort views (§7.2 acceptance 2 and 4) ───────────────────

@pytest.mark.django_db
class TestInstructorAndCohort:
    def test_instructor_view_lists_learners(self, course_data, student, enrolled, instructor, modules):
        service = CourseMapService()
        result = service.for_instructor(course_data["course"], instructor)
        assert result["course_id"] == course_data["course"].id
        assert len(result["learners"]) == 1
        assert result["learners"][0]["student_id"] == student.id
        assert "cohort" in result

    def test_cohort_view_counts_covered_per_module(self, course_data, student, enrolled, modules):
        service = CourseMapService(covered_rule=D5_OPTION_A)
        result = service.for_course_cohort(course_data["course"])
        m1 = next(m for m in result["modules"] if m["title"] == "Module 1")
        assert m1["covered_count"] == 0
        assert m1["remaining_count"] == 1
        assert m1["total"] == 1
        assert m1["covered_proportion"] == 0.0

    def test_cohort_updates_when_progress_changes(self, course_data, student, enrolled, modules):
        """Module status changes only when its underlying record changes."""
        ContentProgress.objects.create(
            enrollment=enrolled, content_item=modules["i1"], completed_at=timezone.now(),
        )
        service = CourseMapService()
        result = service.for_course_cohort(course_data["course"])
        m1 = next(m for m in result["modules"] if m["title"] == "Module 1")
        # Only 1 of 2 items completed — still not covered
        assert m1["covered_count"] == 0

        ContentProgress.objects.create(
            enrollment=enrolled, content_item=modules["i2"], completed_at=timezone.now(),
        )
        result = service.for_course_cohort(course_data["course"])
        m1 = next(m for m in result["modules"] if m["title"] == "Module 1")
        assert m1["covered_count"] == 1


# ── Summary counts ─────────────────────────────────────────────────────────

@pytest.mark.django_db
class TestSummary:
    def test_summary_counts(self, course_data, student, enrolled, modules):
        ContentProgress.objects.create(
            enrollment=enrolled, content_item=modules["i1"], completed_at=timezone.now(),
        )
        ContentProgress.objects.create(
            enrollment=enrolled, content_item=modules["i2"], completed_at=timezone.now(),
        )
        service = CourseMapService(covered_rule=D5_OPTION_A)
        result = service.for_student(course_data["course"], student)
        assert result["summary"] == {"covered": 1, "remaining": 1, "total": 2}

    def test_remaining_work_named(self, course_data, student, enrolled, modules):
        """Remaining work names the incomplete items (§7.1)."""
        ContentProgress.objects.create(
            enrollment=enrolled, content_item=modules["i1"], completed_at=timezone.now(),
        )
        service = CourseMapService()
        result = service.for_student(course_data["course"], student)
        m1 = next(m for m in result["modules"] if m["title"] == "Module 1")
        assert m1["remaining_work"] == ["M1 Video"]


# ── Default rule ───────────────────────────────────────────────────────────

@pytest.mark.django_db
class TestDefaultRule:
    def test_default_is_option_a(self):
        assert DEFAULT_COVERED_RULE == D5_OPTION_A

    def test_service_reports_its_rule(self, course_data, student, enrolled, modules):
        service = CourseMapService(covered_rule=D5_OPTION_B)
        result = service.for_student(course_data["course"], student)
        assert result["covered_rule"] == D5_OPTION_B


# ── Routed learner endpoint: GET /api/course-map/?course_id=<id> ──────────
# Regression (student dashboard "Course map unavailable."): a course with
# no map data must return a well-formed empty map with 200 for an enrolled
# student, and a student who is not enrolled must not receive the course's
# module structure.

@pytest.mark.django_db
class TestLearnerEndpointEmptyMap:
    def _get(self, user, course):
        from rest_framework.test import APIClient
        client = APIClient()
        client.force_authenticate(user=user)
        return client.get("/api/course-map/", {"course_id": course.id})

    def test_enrolled_student_course_without_modules_gets_200_empty_map(
        self, course_data, student, enrolled,
    ):
        res = self._get(student, course_data["course"])
        assert res.status_code == 200
        assert res.data["course_id"] == course_data["course"].id
        assert res.data["modules"] == []
        assert res.data["covered_count"] == 0
        assert res.data["total_count"] == 0
        assert res.data["next_remaining_module_id"] is None

    def test_enrolled_student_with_modules_sees_them(
        self, course_data, student, enrolled, modules,
    ):
        res = self._get(student, course_data["course"])
        assert res.status_code == 200
        assert res.data["total_count"] == 2
        assert [m["title"] for m in res.data["modules"]] == ["Module 1", "Module 2"]

    def test_unenrolled_student_gets_empty_map_not_course_structure(
        self, course_data, modules, db,
    ):
        from django.contrib.auth import get_user_model
        stranger = get_user_model().objects.create(
            email="outsider@test.com", first_name="Out", last_name="Sider",
            role="student", is_active=True,
        )
        res = self._get(stranger, course_data["course"])
        assert res.status_code == 200
        assert res.data["modules"] == []
        assert res.data["total_count"] == 0
