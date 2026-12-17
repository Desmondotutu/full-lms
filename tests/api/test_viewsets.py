"""
API viewsets integration tests with RBAC permission checks.

Verifies that:
1. CRUD operations on courses/modules/content-items are permission-gated
2. Enrollment workflow (enroll → drop, add-drop request → approve/deny) works
3. Gradebook scoring, calculation, and publication are correctly restricted
4. Deny-by-default: unauthenticated and unprivileged users get 403
5. Reference data endpoints respect admin-only mutations
"""

from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.test import force_authenticate

from academic.api.views import (
    AddDropRequestViewSet,
    AssessmentComponentViewSet,
    CourseModuleViewSet,
    CourseOfferingViewSet,
    CourseViewSet,
    DepartmentViewSet,
    EnrollmentViewSet,
    GradeRecordViewSet,
    InstitutionViewSet,
    ScoreEntryViewSet,
)
from core_platform.rbac import AuthContext, Permission, PolicyViolation, authorize, has_permission

User = get_user_model()

# ── Helpers ────────────────────────────────────────────────────────────────


def _make_user(role: str, email: str = "test@aviatolms.com") -> User:
    """Create a test user with the given role."""
    return User.objects.create(
        email=email,
        first_name="Test",
        last_name=role.title(),
        role=role,
        is_active=True,
    )


def _make_term(session):
    """Create a Term with future deadlines so enrollment tests work."""
    from academic.models import Term

    now = timezone.now().date()
    return Term.objects.create(
        session=session,
        name="Fall 2025",
        code="F25",
        start_date=now,
        end_date=now + timedelta(days=120),
        registration_open=now - timedelta(days=30),
        registration_close=now + timedelta(days=30),
        add_deadline=now + timedelta(days=14),
        drop_deadline=now + timedelta(days=30),
        grade_submission_deadline=now + timedelta(days=135),
    )


def _setup_schema(cursor):
    """Create the test schema and tables needed for API tests."""
    cursor.execute("CREATE SCHEMA IF NOT EXISTS test_api;")
    # Use the real schema's tables — if the test DB is already migrated,
    # we rely on the test_db fixture to have the right search_path set.


# ── Course API Tests ───────────────────────────────────────────────────────


class TestCourseAPI:
    """CRUD operations on /api/courses/ with RBAC."""

    @pytest.fixture(autouse=True)
    def setup(self, db):
        """Create users of each role type."""
        self.admin = _make_user("institution_admin", "admin@test.com")
        self.instructor = _make_user("instructor", "instructor@test.com")
        self.student = _make_user("student", "student@test.com")
        # Reference data needed for course creation
        from academic.models import Institution

        self.institution = Institution.objects.create(name="Test University", short_name="TU")

    def test_list_courses_accessible_to_authenticated(self, request_factory):
        """Any authenticated user can list courses."""
        for user in [self.admin, self.instructor, self.student]:
            request = request_factory.get("/api/courses/")
            request.user = user
            view = CourseViewSet.as_view({"get": "list"})
            response = view(request)
            assert (
                response.status_code == 200
            ), f"Expected 200 for {user.role}, got {response.status_code}"

    def test_create_course_requires_admin(self, request_factory):
        """Only institution_admin can create courses; instructor + student denied."""
        payload = {
            "institution": self.institution.id,
            "code": "CS101",
            "title": "Intro to CS",
            "credits": 3,
            "level": "undergraduate",
        }
        # Admin should succeed
        request = request_factory.post("/api/courses/", payload, content_type="application/json")
        force_authenticate(request, user=self.admin)
        view = CourseViewSet.as_view({"post": "create"})
        response = view(request)
        assert (
            response.status_code == 201
        ), f"Admin create: expected 201, got {response.status_code}: {response.data}"

        # An instructor is refused, as this test's name always claimed:
        # teaching a course does not grant the right to add records to the
        # institution's catalogue. They author content inside courses they
        # are assigned to instead.
        payload2 = {
            "institution": self.institution.id,
            "code": "CS102",
            "title": "Data Structures",
            "credits": 4,
            "level": "undergraduate",
        }
        request = request_factory.post("/api/courses/", payload2, content_type="application/json")
        force_authenticate(request, user=self.instructor)
        view = CourseViewSet.as_view({"post": "create"})
        response = view(request)
        assert (
            response.status_code == 403
        ), f"Instructor create: expected 403, got {response.status_code}: {response.data}"
        from academic.models import Course

        assert not Course.objects.filter(
            code="CS102"
        ).exists(), "a refused create must not leave a catalogue row behind"

        # Student should be denied
        request = request_factory.post("/api/courses/", payload, content_type="application/json")
        force_authenticate(request, user=self.student)
        view = CourseViewSet.as_view({"post": "create"})
        response = view(request)
        assert response.status_code in (
            403,
            401,
        ), f"Student create: expected 403, got {response.status_code}"

    def test_update_course_instructor_can_edit(self, request_factory):
        """Instructor can edit existing courses (COURSE_EDIT permission)."""
        from academic.models import Course

        course = Course.objects.create(
            institution=self.institution,
            code="CS102",
            title="Data Structures",
            credits=3,
            level="undergraduate",
        )
        payload = {"title": "Advanced Data Structures"}
        # Instructor should be able to edit
        request = request_factory.patch(
            f"/api/courses/{course.id}/", payload, content_type="application/json"
        )
        force_authenticate(request, user=self.instructor)
        view = CourseViewSet.as_view({"patch": "partial_update"})
        response = view(request, pk=course.id)
        assert (
            response.status_code == 200
        ), f"Instructor edit: expected 200, got {response.status_code}"

        # Student cannot edit
        request = request_factory.patch(
            f"/api/courses/{course.id}/", payload, content_type="application/json"
        )
        force_authenticate(request, user=self.student)
        response = view(request, pk=course.id)
        assert response.status_code in (
            403,
            401,
        ), f"Student edit: expected 403, got {response.status_code}"

    def test_delete_course_admin_only(self, request_factory):
        """Only institution_admin can delete courses."""
        from academic.models import Course

        course = Course.objects.create(
            institution=self.institution,
            code="CS103",
            title="Algorithms",
            credits=3,
            level="undergraduate",
        )
        view = CourseViewSet.as_view({"delete": "destroy"})

        # Student cannot delete
        request = request_factory.delete(f"/api/courses/{course.id}/")
        force_authenticate(request, user=self.student)
        response = view(request, pk=course.id)
        assert response.status_code in (
            403,
            401,
        ), f"Student delete: expected 403, got {response.status_code}"

        # Admin can delete
        request = request_factory.delete(f"/api/courses/{course.id}/")
        force_authenticate(request, user=self.admin)
        response = view(request, pk=course.id)
        assert (
            response.status_code == 204
        ), f"Admin delete: expected 204, got {response.status_code}"


# ── Offering API Tests ─────────────────────────────────────────────────────


class TestOfferingAPI:
    """Course offering management."""

    @pytest.fixture(autouse=True)
    def setup(self, db):
        self.admin = _make_user("institution_admin", "admin@test.com")
        self.instructor = _make_user("instructor", "instructor@test.com")
        self.student = _make_user("student", "student@test.com")
        from academic.models import AcademicSession, Course, Institution

        self.institution = Institution.objects.create(name="Test U", short_name="TU")
        self.course = Course.objects.create(
            institution=self.institution,
            code="CS201",
            title="OS",
            credits=3,
            level="undergraduate",
        )
        self.session = AcademicSession.objects.create(
            institution=self.institution,
            name="2025-2026",
            code="AY25",
            start_date="2025-09-01",
            end_date="2026-06-15",
        )
        self.term = _make_term(self.session)

    def test_create_offering_admin_or_instructor(self, request_factory):
        """Admin and instructor can create course offerings.

        An offering is a *section of an existing course*, not a catalogue
        entry, so an instructor keeps this right — the restriction is on
        creating and deleting Courses themselves.
        """
        payload = {
            "course": self.course.id,
            "term": self.term.id,
            "section": "A",
            "capacity": 30,
            "status": "open",
        }
        view = CourseOfferingViewSet.as_view({"post": "create"})

        # Instructor should be able to create
        request = request_factory.post("/api/offerings/", payload, content_type="application/json")
        force_authenticate(request, user=self.instructor)
        response = view(request)
        assert (
            response.status_code == 201
        ), f"Instructor create: expected 201, got {response.status_code}"

        # Student cannot create
        request = request_factory.post("/api/offerings/", payload, content_type="application/json")
        force_authenticate(request, user=self.student)
        response = view(request)
        assert response.status_code in (
            403,
            401,
        ), f"Student create: expected 403, got {response.status_code}"


# ── Module & Content Item API Tests ────────────────────────────────────────


class TestModuleAPI:
    """Course module management."""

    @pytest.fixture(autouse=True)
    def setup(self, db):
        self.admin = _make_user("institution_admin", "admin@test.com")
        self.instructor = _make_user("instructor", "instructor@test.com")
        self.student = _make_user("student", "student@test.com")
        from academic.models import AcademicSession, Course, Institution

        self.institution = Institution.objects.create(name="Test U", short_name="TU")
        self.course = Course.objects.create(
            institution=self.institution,
            code="CS301",
            title="Networks",
            credits=3,
            level="undergraduate",
        )
        # A term so the test can make the instructor an offering's teacher,
        # which is what actually grants write access to the course.
        self.session = AcademicSession.objects.create(
            institution=self.institution,
            name="2025-2026",
            start_date="2025-09-01",
            end_date="2026-06-15",
        )
        self.term = _make_term(self.session)

    def test_create_module_requires_course_editor(self, request_factory):
        """Only a course's own staff can create modules in it.

        Being an `instructor` is not enough on its own: the role grants
        COURSE_EDIT institution-wide, so if that were the whole check any
        instructor could write modules into any course. Membership is the
        second requirement (academic.services.course_access).
        """
        payload = {"course": self.course.id, "title": "Week 1: Intro", "order": 1}
        view = CourseModuleViewSet.as_view({"post": "create"})

        # An instructor with no relation to the course is refused.
        request = request_factory.post("/api/modules/", payload, content_type="application/json")
        force_authenticate(request, user=self.instructor)
        response = view(request)
        assert (
            response.status_code == 403
        ), f"Unassigned instructor: expected 403, got {response.status_code}"

        # Assign them to the course; now the same request succeeds.
        from academic.models import CourseOffering

        CourseOffering.objects.create(
            course=self.course,
            term=self.term,
            section="01",
            instructor=self.instructor,
            status="open",
        )
        request = request_factory.post("/api/modules/", payload, content_type="application/json")
        force_authenticate(request, user=self.instructor)
        response = view(request)
        assert (
            response.status_code == 201
        ), f"Instructor create: expected 201, got {response.status_code}"

        # Student cannot create
        request = request_factory.post("/api/modules/", payload, content_type="application/json")
        force_authenticate(request, user=self.student)
        response = view(request)
        assert response.status_code in (
            403,
            401,
        ), f"Student create: expected 403, got {response.status_code}"


# ── Enrollment API Tests ───────────────────────────────────────────────────


class TestEnrollmentAPI:
    """Enrollment assignment and add-drop workflow."""

    @pytest.fixture(autouse=True)
    def setup(self, db):
        self.admin = _make_user("institution_admin", "admin@test.com")
        self.instructor = _make_user("instructor", "instructor@test.com")
        self.student = _make_user("student", "student@test.com")
        self.student2 = _make_user("student", "student2@test.com")
        from academic.models import AcademicSession, Course, CourseOffering, Institution

        self.institution = Institution.objects.create(name="Test U", short_name="TU")
        self.course = Course.objects.create(
            institution=self.institution,
            code="CS401",
            title="AI",
            credits=3,
            level="undergraduate",
        )
        self.session = AcademicSession.objects.create(
            institution=self.institution,
            name="2025-2026",
            code="AY25",
            start_date="2025-09-01",
            end_date="2026-06-15",
        )
        self.term = _make_term(self.session)
        self.offering = CourseOffering.objects.create(
            course=self.course,
            term=self.term,
            section="A1",
            capacity=30,
            status="open",
        )

    def test_enrollment_list_instructor_scoped(self, request_factory):
        """Instructors can view enrollments."""
        view = EnrollmentViewSet.as_view({"get": "list"})
        request = request_factory.get("/api/enrollments/")
        force_authenticate(request, user=self.instructor)
        response = view(request)
        assert (
            response.status_code == 200
        ), f"Instructor view: expected 200, got {response.status_code}"

    def test_add_drop_request_student_enrollment_flow(self, request_factory):
        """A student creates an add-drop request; admin approves it."""
        # Step 1: Student creates an 'add' request
        view = AddDropRequestViewSet.as_view({"post": "create"})
        payload = {
            "student": self.student.id,
            "course_offering": self.offering.id,
            "request_type": "add",
        }
        request = request_factory.post(
            "/api/add-drop-requests/", payload, content_type="application/json"
        )
        force_authenticate(request, user=self.student)
        response = view(request)
        assert (
            response.status_code == 201
        ), f"Student add request: expected 201, got {response.status_code}"

        # Step 2: Admin approves the request
        request_id = response.data["id"]
        view_approve = AddDropRequestViewSet.as_view({"post": "approve"})
        request = request_factory.post(f"/api/add-drop-requests/{request_id}/approve/")
        force_authenticate(request, user=self.admin)
        response = view_approve(request, pk=request_id)
        assert (
            response.status_code == 200
        ), f"Admin approve: expected 200, got {response.status_code}"
        assert response.data["status"] == "approved"

    def test_student_cannot_approve_own_request(self, request_factory):
        """A student cannot approve their own add-drop request."""
        # Create the request
        view_create = AddDropRequestViewSet.as_view({"post": "create"})
        payload = {
            "student": self.student.id,
            "course_offering": self.offering.id,
            "request_type": "add",
        }
        request = request_factory.post(
            "/api/add-drop-requests/", payload, content_type="application/json"
        )
        force_authenticate(request, user=self.student)
        response = view_create(request)
        request_id = response.data["id"]

        # Student tries to approve
        view_approve = AddDropRequestViewSet.as_view({"post": "approve"})
        request = request_factory.post(f"/api/add-drop-requests/{request_id}/approve/")
        force_authenticate(request, user=self.student)
        response = view_approve(request, pk=request_id)
        assert response.status_code in (
            403,
            401,
        ), f"Student self-approve: expected 403, got {response.status_code}"


# ── Gradebook API Tests ────────────────────────────────────────────────────


class TestGradebookAPI:
    """Assessment, scoring, and grade publication."""

    @pytest.fixture(autouse=True)
    def setup(self, db):
        self.admin = _make_user("institution_admin", "admin@test.com")
        self.instructor = _make_user("instructor", "instructor@test.com")
        self.student = _make_user("student", "student@test.com")
        from academic.models import (
            AcademicSession,
            AssessmentComponent,
            Course,
            CourseOffering,
            Enrollment,
            GradeRecord,
            Institution,
        )

        self.institution = Institution.objects.create(name="Test U", short_name="TU")
        self.course = Course.objects.create(
            institution=self.institution,
            code="CS501",
            title="ML",
            credits=3,
            level="undergraduate",
        )
        self.session = AcademicSession.objects.create(
            institution=self.institution,
            name="2025-2026",
            code="AY25",
            start_date="2025-09-01",
            end_date="2026-06-15",
        )
        self.term = _make_term(self.session)
        self.offering = CourseOffering.objects.create(
            course=self.course,
            term=self.term,
            section="B1",
            capacity=30,
            status="open",
        )
        self.component = AssessmentComponent.objects.create(
            course_offering=self.offering,
            name="Exam 1",
            max_score=100,
            weight=30,
            order=1,
        )
        # Enroll the student
        self.enrollment = Enrollment.objects.create(
            student=self.student,
            course_offering=self.offering,
            status="active",
        )
        self.grade_record = GradeRecord.objects.create(
            student=self.student,
            course_offering=self.offering,
            total_score=0,
            state="draft",
        )

    def test_instructor_can_create_assessment(self, request_factory):
        """An offering's own instructor can create assessment components.

        The offering starts with no instructor, which is why the assignment
        below is part of the test: the role alone no longer grants write
        access to a course the user is not attached to.
        """
        payload = {
            "course_offering": self.offering.id,
            "name": "Final Exam",
            "max_score": 100,
            "weight": 40,
            "order": 2,
        }
        view = AssessmentComponentViewSet.as_view({"post": "create"})

        # Before assignment, even an instructor is refused.
        request = request_factory.post(
            "/api/assessment-components/", payload, content_type="application/json"
        )
        force_authenticate(request, user=self.instructor)
        response = view(request)
        assert (
            response.status_code == 403
        ), f"Unassigned instructor: expected 403, got {response.status_code}"

        self.offering.instructor = self.instructor
        self.offering.save(update_fields=["instructor"])

        # Instructor can create
        request = request_factory.post(
            "/api/assessment-components/", payload, content_type="application/json"
        )
        force_authenticate(request, user=self.instructor)
        response = view(request)
        assert (
            response.status_code == 201
        ), f"Instructor create: expected 201, got {response.status_code}"

        # Student cannot create
        request = request_factory.post(
            "/api/assessment-components/", payload, content_type="application/json"
        )
        force_authenticate(request, user=self.student)
        response = view(request)
        assert response.status_code in (
            403,
            401,
        ), f"Student create: expected 403, got {response.status_code}"

    def test_instructor_can_grade(self, request_factory):
        """An offering's own instructor can assign scores to its students.

        The binding to the offering is part of the test, as it is for
        assessment creation: `instructor` holds ASSESSMENT_GRADE
        institution-wide, so without a membership check any instructor on the
        platform could enter marks into any course by naming its component id.
        """
        payload = {
            "student": self.student.id,
            "component": self.component.id,
            "earned_score": "85.00",
        }
        view = ScoreEntryViewSet.as_view({"post": "create"})

        # Not yet attached to the offering: refused.
        request = request_factory.post(
            "/api/score-entries/", payload, content_type="application/json"
        )
        force_authenticate(request, user=self.instructor)
        response = view(request)
        assert (
            response.status_code == 403
        ), f"Unassigned instructor: expected 403, got {response.status_code}"

        self.offering.instructor = self.instructor
        self.offering.save(update_fields=["instructor"])

        request = request_factory.post(
            "/api/score-entries/", payload, content_type="application/json"
        )
        force_authenticate(request, user=self.instructor)
        response = view(request)
        assert (
            response.status_code == 201
        ), f"Instructor grade: expected 201, got {response.status_code}"
        assert response.data["earned_score"] == "85.00"

    def test_student_cannot_assign_grades(self, request_factory):
        """Students cannot assign scores."""
        payload = {
            "student": self.student.id,
            "assessment_component": self.component.id,
            "earned_score": "95.00",
        }
        view = ScoreEntryViewSet.as_view({"post": "create"})

        request = request_factory.post(
            "/api/score-entries/", payload, content_type="application/json"
        )
        force_authenticate(request, user=self.student)
        response = view(request)
        assert response.status_code in (
            403,
            401,
        ), f"Student grade: expected 403, got {response.status_code}"

    def test_instructor_can_publish_grades(self, request_factory):
        """Instructor can publish draft grade records."""
        view = GradeRecordViewSet.as_view({"post": "publish"})
        request = request_factory.post(f"/api/grade-records/{self.grade_record.id}/publish/")
        force_authenticate(request, user=self.instructor)
        response = view(request, pk=self.grade_record.id)
        assert response.status_code in (
            200,
            201,
        ), f"Instructor publish: expected 200/201, got {response.status_code}"

    def test_student_cannot_publish_grades(self, request_factory):
        """Students cannot publish grade records."""
        view = GradeRecordViewSet.as_view({"post": "publish"})
        request = request_factory.post(f"/api/grade-records/{self.grade_record.id}/publish/")
        force_authenticate(request, user=self.student)
        response = view(request, pk=self.grade_record.id)
        assert response.status_code in (
            403,
            401,
        ), f"Student publish: expected 403, got {response.status_code}"

    def test_student_can_view_own_grades(self, request_factory):
        """Students can view grade records (their own)."""
        view = GradeRecordViewSet.as_view({"get": "list"})
        request = request_factory.get("/api/grade-records/")
        request.user = self.student
        response = view(request)
        assert (
            response.status_code == 200
        ), f"Student view grades: expected 200, got {response.status_code}"


# ── Reference Data API Tests ───────────────────────────────────────────────


class TestReferenceDataAPI:
    """Institutions, departments, programs etc."""

    @pytest.fixture(autouse=True)
    def setup(self, db):
        self.admin = _make_user("institution_admin", "admin@test.com")
        self.instructor = _make_user("instructor", "instructor@test.com")
        self.student = _make_user("student", "student@test.com")

    def test_student_cannot_create_institution(self, request_factory):
        """Only admin manages reference data."""
        payload = {"name": "New Uni", "short_name": "NU"}
        view = InstitutionViewSet.as_view({"post": "create"})

        request = request_factory.post(
            "/api/institutions/", payload, content_type="application/json"
        )
        force_authenticate(request, user=self.student)
        response = view(request)
        assert response.status_code in (
            403,
            401,
        ), f"Student create institution: expected 403, got {response.status_code}"

    def test_student_cannot_create_department(self, request_factory):
        """Only admin manages departments."""
        payload = {"name": "Physics", "code": "PHYS"}
        view = DepartmentViewSet.as_view({"post": "create"})

        request = request_factory.post(
            "/api/departments/", payload, content_type="application/json"
        )
        force_authenticate(request, user=self.student)
        response = view(request)
        assert response.status_code in (
            403,
            401,
        ), f"Student create department: expected 403, got {response.status_code}"

    def test_instructor_cannot_create_institution(self, request_factory):
        """Instructors cannot create reference data."""
        payload = {"name": "New Uni", "short_name": "NU"}
        view = InstitutionViewSet.as_view({"post": "create"})

        request = request_factory.post(
            "/api/institutions/", payload, content_type="application/json"
        )
        force_authenticate(request, user=self.instructor)
        response = view(request)
        assert response.status_code in (
            403,
            401,
        ), f"Instructor create: expected 403, got {response.status_code}"

    def test_admin_can_create_institution(self, request_factory):
        """Admin can create reference data."""
        payload = {"name": "Admin University", "short_name": "AU"}
        view = InstitutionViewSet.as_view({"post": "create"})

        request = request_factory.post(
            "/api/institutions/", payload, content_type="application/json"
        )
        force_authenticate(request, user=self.admin)
        response = view(request)
        assert (
            response.status_code == 201
        ), f"Admin create: expected 201, got {response.status_code}: {response.data}"


# ── Auth & Unauthenticated Tests ───────────────────────────────────────────


class TestUnauthenticatedAccess:
    """All API endpoints should require authentication."""

    def test_unauthenticated_cannot_access_courses(self, request_factory):
        view = CourseViewSet.as_view({"get": "list"})
        request = request_factory.get("/api/courses/")
        response = view(request)
        assert response.status_code in (
            401,
            403,
            302,
        ), f"Expected auth error, got {response.status_code}"

    def test_unauthenticated_cannot_access_enrollments(self, request_factory):
        view = EnrollmentViewSet.as_view({"get": "list"})
        request = request_factory.get("/api/enrollments/")
        response = view(request)
        assert response.status_code in (
            401,
            403,
            302,
        ), f"Expected auth error, got {response.status_code}"

    def test_unauthenticated_cannot_access_gradebook(self, request_factory):
        view = GradeRecordViewSet.as_view({"get": "list"})
        request = request_factory.get("/api/grade-records/")
        response = view(request)
        assert response.status_code in (
            401,
            403,
            302,
        ), f"Expected auth error, got {response.status_code}"


# ── RBAC Deny-By-Default Tests ─────────────────────────────────────────────


class TestDenyByDefault:
    """Verify the core RBAC engine denies unknown roles."""

    def test_unknown_role_has_no_permissions(self, db):
        """A role not defined in ROLE_PERMISSIONS gets no permissions."""
        unknown_user = _make_user("student", "unknown-role-test@test.com")
        unknown_user.role = "nonexistent_role"
        assert not has_permission(unknown_user, Permission.COURSE_CREATE)

    def test_student_cannot_manage_courses(self, db):
        """Student cannot create courses."""
        student = _make_user("student", "student-perm-test@test.com")
        assert not has_permission(student, Permission.COURSE_CREATE)

    def test_student_cannot_manage_enrollments(self, db):
        """Student cannot manage other students' enrollments."""
        student = _make_user("student", "student-enroll-test@test.com")
        assert not has_permission(student, Permission.ENROLLMENT_MANAGE)

    def test_authorize_raises_on_denial(self, db):
        """authorize() raises PolicyViolation when permission is missing."""
        user = _make_user("student", "deny-test@test.com")
        ctx = AuthContext(user=user)
        with pytest.raises(PolicyViolation):
            authorize(Permission.COURSE_CREATE, ctx)

    def test_authorize_passes_for_granted(self, db):
        """authorize() succeeds when permission is granted."""
        user = _make_user("institution_admin", "grant-test@test.com")
        ctx = AuthContext(user=user)
        try:
            authorize(Permission.COURSE_CREATE, ctx)
        except PolicyViolation:
            pytest.fail("Admin should have COURSE_CREATE permission")
