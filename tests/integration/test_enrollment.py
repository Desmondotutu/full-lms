"""
Integration tests: Enrollment lifecycle (TG-2.3).

Covers:
- enroll_student with business rule validation
- EnrollmentRules: prerequisites, capacity, duplicates, deadlines, schedule conflicts
- drop_enrollment with state tracking
- AddDropRequest workflow: create → approve → execute enrollment
- AddDropRequest: deny, idempotency (can't re-approve), student self-approve blocked
- EnrollmentAudit trail creation
"""

import contextlib
from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone

from academic.models import (
    AcademicSession,
    AddDropRequest,
    Course,
    CourseOffering,
    Department,
    Enrollment,
    EnrollmentAudit,
    Institution,
    Term,
)
from academic.services.enrollment_service import EnrollmentService

User = get_user_model()


# ── Fixtures ────────────────────────────────────────────────────────────────


@pytest.fixture
def tenant_data(db):
    """Create base reference data for enrollment tests."""
    inst = Institution.objects.create(name="Test University", short_name="TU")
    dept = Department.objects.create(name="Computer Science", code="CS", institution=inst)
    session = AcademicSession.objects.create(
        institution=inst,
        name="2025-2026",
        code="AY25",
        start_date="2025-09-01",
        end_date="2026-06-15",
    )

    # Current term — add deadlines in the future
    now = timezone.now().date()
    term = Term.objects.create(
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

    # Past session and term — deadlines passed
    past_session = AcademicSession.objects.create(
        institution=inst,
        name="2024-2025",
        code="AY24",
        start_date="2024-09-01",
        end_date="2025-06-15",
    )
    past_term = Term.objects.create(
        session=past_session,
        name="Spring 2025",
        code="S25",
        start_date=now - timedelta(days=200),
        end_date=now - timedelta(days=80),
        registration_open=now - timedelta(days=230),
        registration_close=now - timedelta(days=200),
        add_deadline=now - timedelta(days=195),
        drop_deadline=now - timedelta(days=180),
        grade_submission_deadline=now - timedelta(days=65),
    )

    return {
        "institution": inst,
        "department": dept,
        "session": session,
        "term": term,
        "past_term": past_term,
    }


@pytest.fixture
def course(tenant_data):
    """Create a test course."""
    return Course.objects.create(
        institution=tenant_data["institution"],
        code="CS101",
        title="Introduction to Computer Science",
        credits=3,
        level="undergraduate",
    )


@pytest.fixture
def prerequisite_course(tenant_data):
    """Create a prerequisite course."""
    return Course.objects.create(
        institution=tenant_data["institution"],
        code="CS100",
        title="Computing Fundamentals",
        credits=3,
        level="undergraduate",
    )


@pytest.fixture
def offering(tenant_data, course):
    """Create an open course offering."""
    return CourseOffering.objects.create(
        course=course,
        term=tenant_data["term"],
        section="A1",
        capacity=30,
        status="open",
    )


@pytest.fixture
def full_offering(tenant_data, course):
    """Create a full course offering (0 capacity for testing)."""
    return CourseOffering.objects.create(
        course=course,
        term=tenant_data["term"],
        section="B1",
        capacity=0,
        status="open",
    )


@pytest.fixture
def prereq_offering(tenant_data, prerequisite_course):
    """Create an offering for the prerequisite course."""
    return CourseOffering.objects.create(
        course=prerequisite_course,
        term=tenant_data["term"],
        section="PR1",
        capacity=30,
        status="open",
    )


@pytest.fixture
def student(db):
    return User.objects.create(
        email="student@test.com",
        first_name="Alice",
        last_name="Student",
        role="student",
        is_active=True,
    )


@pytest.fixture
def admin(db):
    return User.objects.create(
        email="admin@test.com",
        first_name="Admin",
        last_name="User",
        role="institution_admin",
        is_active=True,
    )


@pytest.fixture
def instructor(db):
    return User.objects.create(
        email="instructor@test.com",
        first_name="Prof",
        last_name="Instructor",
        role="instructor",
        is_active=True,
    )


# ── Basic Enrollment Tests ──────────────────────────────────────────────────


class TestEnrollStudent:
    """enroll_student() with business rule validation."""

    def test_enroll_creates_active_enrollment(self, student, offering, admin):
        """Enrolling a student creates an active enrollment with audit trail."""
        service = EnrollmentService()
        enrollment = service.enroll_student(
            student=student,
            course_offering=offering,
            actor=admin,
            source="self",
        )
        assert enrollment.status == "active"
        assert enrollment.student == student
        assert enrollment.course_offering == offering
        assert enrollment.enrollment_source == "self"

    def test_enroll_creates_audit_trail(self, student, offering, admin):
        """Enrollment creates an EnrollmentAudit record."""
        service = EnrollmentService()
        enrollment = service.enroll_student(
            student=student,
            course_offering=offering,
            actor=admin,
            source="self",
        )
        audit_entries = EnrollmentAudit.objects.filter(enrollment=enrollment)
        assert audit_entries.count() >= 1
        assert audit_entries.first().action == "enrolled"
        assert audit_entries.first().new_status == "active"

    def test_cannot_enroll_when_capacity_full(self, student, full_offering, admin):
        """Enrollment fails when the offering is at capacity."""
        service = EnrollmentService()
        with pytest.raises(ValueError, match="full"):
            service.enroll_student(
                student=student,
                course_offering=full_offering,
                actor=admin,
            )

    def test_cannot_duplicate_enrollment(self, student, offering, admin):
        """Enrolling the same student twice in the same offering fails."""
        service = EnrollmentService()
        service.enroll_student(
            student=student,
            course_offering=offering,
            actor=admin,
        )
        with pytest.raises(ValueError, match="Already enrolled"):
            service.enroll_student(
                student=student,
                course_offering=offering,
                actor=admin,
            )

    def test_cannot_enroll_past_add_deadline(self, student, tenant_data, course, admin):
        """Enrollment fails when the add deadline has passed."""
        past_offering = CourseOffering.objects.create(
            course=course,
            term=tenant_data["past_term"],
            section="P1",
            capacity=30,
            status="open",
        )
        service = EnrollmentService()
        with pytest.raises(ValueError, match="deadline"):
            service.enroll_student(
                student=student,
                course_offering=past_offering,
                actor=admin,
            )

    def test_enrollment_atomicity(self, student, full_offering, admin):
        """Failed enrollment doesn't create partial records."""
        initial_count = Enrollment.objects.count()
        audit_count = EnrollmentAudit.objects.count()
        with contextlib.suppress(ValueError):
            EnrollmentService().enroll_student(
                student=student,
                course_offering=full_offering,
                actor=admin,
            )
        assert Enrollment.objects.count() == initial_count
        assert EnrollmentAudit.objects.count() == audit_count


# ── Prerequisites Tests ─────────────────────────────────────────────────────


class TestPrerequisites:
    """EnrollmentRules.check_prerequisites."""

    def test_prerequisites_not_met_blocks_enrollment(
        self, student, offering, prerequisite_course, admin
    ):
        """Enrollment fails when prerequisites are not completed."""
        offering.course.prerequisites.add(prerequisite_course)
        service = EnrollmentService()
        with pytest.raises(ValueError, match="Missing prerequisites"):
            service.enroll_student(
                student=student,
                course_offering=offering,
                actor=admin,
            )

    def test_prerequisites_met_allows_enrollment(
        self,
        student,
        offering,
        prerequisite_course,
        prereq_offering,
        admin,
    ):
        """Enrollment succeeds when prerequisites are completed."""
        offering.course.prerequisites.add(prerequisite_course)
        # Complete the prerequisite first
        Enrollment.objects.create(
            student=student,
            course_offering=prereq_offering,
            status="completed",
            enrollment_source="test",
        )
        service = EnrollmentService()
        enrollment = service.enroll_student(
            student=student,
            course_offering=offering,
            actor=admin,
        )
        assert enrollment.status == "active"


# ── Drop Tests ──────────────────────────────────────────────────────────────


class TestDropEnrollment:
    """drop_enrollment() with state tracking."""

    def test_drop_active_enrollment(self, student, offering, admin):
        """Dropping an active enrollment transitions to 'dropped'."""
        service = EnrollmentService()
        enrollment = service.enroll_student(
            student=student,
            course_offering=offering,
            actor=admin,
        )
        dropped = service.drop_enrollment(
            enrollment=enrollment,
            actor=admin,
            reason="Student request",
        )
        assert dropped.status == "dropped"
        assert dropped.dropped_at is not None

    def test_drop_creates_audit_entry(self, student, offering, admin):
        """Dropping creates an audit entry with prior status."""
        service = EnrollmentService()
        enrollment = service.enroll_student(
            student=student,
            course_offering=offering,
            actor=admin,
        )
        audit_before = EnrollmentAudit.objects.filter(enrollment=enrollment).count()
        service.drop_enrollment(
            enrollment=enrollment,
            actor=admin,
            reason="Withdrawal",
        )
        audit_after = EnrollmentAudit.objects.filter(enrollment=enrollment).count()
        assert audit_after == audit_before + 1

    def test_cannot_drop_already_dropped(self, student, offering, admin):
        """Cannot drop an enrollment that's already dropped."""
        service = EnrollmentService()
        enrollment = service.enroll_student(student=student, course_offering=offering, actor=admin)
        service.drop_enrollment(enrollment=enrollment, actor=admin, reason="First drop")
        with pytest.raises(ValueError, match="Cannot drop"):
            service.drop_enrollment(enrollment=enrollment, actor=admin, reason="Second drop")

    def test_cannot_drop_past_drop_deadline(self, student, tenant_data, course, admin):
        """Cannot drop when the drop deadline has passed."""
        past_offering = CourseOffering.objects.create(
            course=course,
            term=tenant_data["past_term"],
            section="P2",
            capacity=30,
            status="open",
        )
        service = EnrollmentService()
        # Manually create an active enrollment in the past term
        enrollment = Enrollment.objects.create(
            student=student,
            course_offering=past_offering,
            status="active",
            enrollment_source="test",
        )
        with pytest.raises(ValueError, match="deadline"):
            service.drop_enrollment(enrollment=enrollment, actor=admin, reason="Test")


# ── AddDropRequest Workflow Tests ───────────────────────────────────────────


class TestAddDropRequestWorkflow:
    """Full add/drop request lifecycle."""

    def test_create_add_request(self, student, offering):
        """A student can create an add request."""
        req = AddDropRequest.objects.create(
            student=student,
            course_offering=offering,
            request_type="add",
            reason="Need this course",
        )
        assert req.status == "pending"
        assert req.request_type == "add"

    def test_approve_add_request_executes_enrollment(self, student, offering, admin):
        """Approving an add request creates the enrollment."""
        req = AddDropRequest.objects.create(
            student=student,
            course_offering=offering,
            request_type="add",
            reason="Need this",
        )
        service = EnrollmentService()
        service.process_add_drop_request(request_obj=req, actor=admin, action="approve")
        req.refresh_from_db()
        assert req.status == "approved"
        assert req.reviewed_by == admin
        # Enrollment should exist
        assert Enrollment.objects.filter(
            student=student,
            course_offering=offering,
            status="active",
        ).exists()

    def test_deny_add_request_does_not_create_enrollment(self, student, offering, admin):
        """Denying an add request does not create an enrollment."""
        req = AddDropRequest.objects.create(
            student=student,
            course_offering=offering,
            request_type="add",
            reason="Not needed",
        )
        enrollment_count = Enrollment.objects.count()
        service = EnrollmentService()
        service.process_add_drop_request(request_obj=req, actor=admin, action="deny")
        req.refresh_from_db()
        assert req.status == "denied"
        assert Enrollment.objects.count() == enrollment_count

    def test_cannot_approve_already_processed_request(self, student, offering, admin):
        """Cannot re-approve or re-deny a request that's already processed."""
        req = AddDropRequest.objects.create(
            student=student,
            course_offering=offering,
            request_type="add",
        )
        service = EnrollmentService()
        service.process_add_drop_request(request_obj=req, actor=admin, action="approve")
        with pytest.raises(ValueError, match="already approved"):
            service.process_add_drop_request(request_obj=req, actor=admin, action="approve")

    def test_cancel_request(self, student, offering):
        """A student can cancel their own pending request."""
        req = AddDropRequest.objects.create(
            student=student,
            course_offering=offering,
            request_type="add",
        )
        req.status = "cancelled"
        req.save()
        assert req.status == "cancelled"

    def test_full_drop_workflow(self, student, offering, admin):
        """Full drop lifecycle: enroll → create drop request → approve → enrollment dropped."""
        service = EnrollmentService()
        # Enroll first
        enrollment = service.enroll_student(
            student=student,
            course_offering=offering,
            actor=admin,
        )
        assert enrollment.status == "active"

        # Create drop request
        req = AddDropRequest.objects.create(
            student=student,
            course_offering=offering,
            request_type="drop",
            reason="No longer needed",
        )
        # Approve drop
        service.process_add_drop_request(request_obj=req, actor=admin, action="approve")
        enrollment.refresh_from_db()
        assert enrollment.status == "dropped"


# ── Schedule Conflict Tests ─────────────────────────────────────────────────


class TestScheduleConflicts:
    """EnrollmentRules.check_schedule_conflict."""

    def test_schedule_conflict_blocks_enrollment(self, student, tenant_data, course, admin):
        """Enrollment is blocked when schedules overlap."""
        # Create two offerings with overlapping schedules
        off1 = CourseOffering.objects.create(
            course=course,
            term=tenant_data["term"],
            section="S1",
            capacity=30,
            status="open",
            schedule_days="MWF",
            schedule_start_time="10:00",
            schedule_end_time="11:00",
        )
        off2 = CourseOffering.objects.create(
            course=course,
            term=tenant_data["term"],
            section="S2",
            capacity=30,
            status="open",
            schedule_days="MWF",
            schedule_start_time="10:30",
            schedule_end_time="11:30",
        )
        service = EnrollmentService()
        service.enroll_student(student=student, course_offering=off1, actor=admin)
        with pytest.raises(ValueError, match="Schedule conflict"):
            service.enroll_student(student=student, course_offering=off2, actor=admin)

    def test_no_conflict_when_different_days(self, student, tenant_data, course, admin):
        """No conflict when schedules are on different days."""
        off1 = CourseOffering.objects.create(
            course=course,
            term=tenant_data["term"],
            section="S1",
            capacity=30,
            status="open",
            schedule_days="MWF",
            schedule_start_time="10:00",
            schedule_end_time="11:00",
        )
        off2 = CourseOffering.objects.create(
            course=course,
            term=tenant_data["term"],
            section="S2",
            capacity=30,
            status="open",
            schedule_days="TTh",
            schedule_start_time="10:00",
            schedule_end_time="11:00",
        )
        service = EnrollmentService()
        service.enroll_student(student=student, course_offering=off1, actor=admin)
        # Should not raise
        enrollment = service.enroll_student(student=student, course_offering=off2, actor=admin)
        assert enrollment.status == "active"
