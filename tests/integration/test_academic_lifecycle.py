"""
QA-GATE-2.1: End-to-End Academic Lifecycle Integration Tests

Verifies the full academic lifecycle from institution setup through
course delivery to grade publication using pilot-like data.

Lifecycle: institution → department → program → grading scale →
          session → term → courses → offerings → enrollments →
          assessment components → scores → grade calculation →
          grade publication → correction → verification
"""

import contextlib
from datetime import timedelta
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone

from academic.models import (
    AcademicSession,
    AddDropRequest,
    AssessmentComponent,
    CalendarEvent,
    ContentItem,
    Course,
    CourseModule,
    CourseOffering,
    Department,
    Enrollment,
    EnrollmentAudit,
    GradeCalculator,
    GradePoint,
    GradeRecord,
    GradingScale,
    Institution,
    Program,
    ScoreEntry,
    Term,
)
from academic.services.enrollment_service import EnrollmentService

User = get_user_model()


# ── Fixtures: Pilot Data ─────────────────────────────────────────────────────


@pytest.fixture
def pilot_users(db):
    """Create a full set of users matching a pilot tenant."""
    admin = User.objects.create(
        email="pilot_admin@test.com",
        first_name="Admin",
        last_name="Pilot",
        role="institution_admin",
        is_active=True,
    )
    instructor1 = User.objects.create(
        email="prof_smith@test.com",
        first_name="John",
        last_name="Smith",
        role="instructor",
        is_active=True,
    )
    instructor2 = User.objects.create(
        email="prof_jones@test.com",
        first_name="Sarah",
        last_name="Jones",
        role="instructor",
        is_active=True,
    )
    students = []
    for i in range(1, 11):
        students.append(
            User.objects.create(
                email=f"student{i}@test.com",
                first_name=f"Student{i}",
                last_name=f"Last{i}",
                role="student",
                is_active=True,
                staff_id=f"STU{i:04d}",
            )
        )
    # `registrar` retired into `transcript_officer` (Part VII).
    registrar = User.objects.create(
        email="registrar_pilot@test.com",
        first_name="Reg",
        last_name="Istrar",
        role="transcript_officer",
        is_active=True,
    )
    return {
        "admin": admin,
        "instructor1": instructor1,
        "instructor2": instructor2,
        "students": students,
        "registrar": registrar,
    }


@pytest.fixture
def pilot_institution(db):
    """Create a full institutional hierarchy."""
    inst = Institution.objects.create(
        name="Pilot University",
        short_name="PU",
        email="info@pilotu.edu",
        phone="+1-555-0100",
        max_credit_hours_per_term=18,
        min_credit_hours_full_time=12,
    )
    cs_dept = Department.objects.create(
        institution=inst,
        name="Computer Science",
        code="CS",
    )
    math_dept = Department.objects.create(
        institution=inst,
        name="Mathematics",
        code="MATH",
    )
    eng_dept = Department.objects.create(
        institution=inst,
        name="English",
        code="ENG",
    )
    return {
        "institution": inst,
        "cs_dept": cs_dept,
        "math_dept": math_dept,
        "eng_dept": eng_dept,
    }


@pytest.fixture
def pilot_program(pilot_institution):
    """Create a CS degree program.

    Program.code is globally unique, not per-institution, so the code must be
    unique per run — a literal "BSCS" collides with any other test (or seed
    run) that created the same code in the shared test database.
    """
    import uuid as _uuid

    return Program.objects.create(
        institution=pilot_institution["institution"],
        department=pilot_institution["cs_dept"],
        name="B.Sc. Computer Science",
        code=f"BSCS{_uuid.uuid4().hex[:6]}",
        program_type="bachelor",
        total_credits_required=120,
        core_credits_required=75,
        elective_credits_required=45,
        min_terms=8,
        max_terms=12,
    )


@pytest.fixture
def pilot_grading_scale(pilot_institution):
    """Create a standard 4.0 grading scale."""
    scale = GradingScale.objects.create(
        institution=pilot_institution["institution"],
        name="Standard 4.0",
        scale_type="letter",
        is_default=True,
    )
    grade_data = [
        ("A", "4.00", "90", "100", True, 0),
        ("A-", "3.67", "87", "89", True, 1),
        ("B+", "3.33", "83", "86", True, 2),
        ("B", "3.00", "80", "82", True, 3),
        ("B-", "2.67", "77", "79", True, 4),
        ("C+", "2.33", "73", "76", True, 5),
        ("C", "2.00", "70", "72", True, 6),
        ("C-", "1.67", "67", "69", True, 7),
        ("D+", "1.33", "63", "66", True, 8),
        ("D", "1.00", "60", "62", True, 9),
        ("F", "0.00", "0", "59", False, 10),
    ]
    for letter, gp, lo, hi, passing, order in grade_data:
        GradePoint.objects.create(
            grading_scale=scale,
            letter_grade=letter,
            grade_point=Decimal(gp),
            min_percentage=Decimal(lo),
            max_percentage=Decimal(hi),
            is_passing=passing,
            sort_order=order,
        )
    return scale


@pytest.fixture
def pilot_session_and_term(pilot_institution):
    """Create academic session and current term."""
    today = timezone.now().date()
    session = AcademicSession.objects.create(
        institution=pilot_institution["institution"],
        name="Academic Year 2026-2027",
        code="AY2026-27",
        start_date=today,
        end_date=today + timedelta(days=365),
        is_current=True,
    )
    term = Term.objects.create(
        session=session,
        name="Fall Semester 2026",
        code="FA2026",
        term_type="semester",
        start_date=today,
        end_date=today + timedelta(days=120),
        registration_open=today - timedelta(days=30),
        registration_close=today + timedelta(days=30),
        add_deadline=today + timedelta(days=14),
        drop_deadline=today + timedelta(days=30),
        grade_submission_deadline=today + timedelta(days=115),
    )
    return {"session": session, "term": term}


@pytest.fixture
def pilot_courses_and_offerings(
    pilot_institution, pilot_grading_scale, pilot_session_and_term, pilot_users
):
    """Create courses and offerings for a pilot term."""
    cs_dept = pilot_institution["cs_dept"]
    term = pilot_session_and_term["term"]
    inst = pilot_institution["institution"]

    cs101 = Course.objects.create(
        institution=inst,
        department=cs_dept,
        code="CS101",
        title="Introduction to Programming",
        description="Programming fundamentals using Python.",
        credits=3,
        level="undergraduate",
        grading_scale=pilot_grading_scale,
    )
    cs201 = Course.objects.create(
        institution=inst,
        department=cs_dept,
        code="CS201",
        title="Data Structures",
        description="Linked lists, trees, graphs.",
        credits=4,
        level="undergraduate",
        grading_scale=pilot_grading_scale,
    )
    math101 = Course.objects.create(
        institution=inst,
        department=pilot_institution["math_dept"],
        code="MATH101",
        title="Calculus I",
        description="Limits, derivatives, integrals.",
        credits=3,
        level="undergraduate",
        grading_scale=pilot_grading_scale,
    )
    eng101 = Course.objects.create(
        institution=inst,
        department=pilot_institution["eng_dept"],
        code="ENG101",
        title="Academic Writing",
        description="College-level writing skills.",
        credits=3,
        level="undergraduate",
        grading_scale=pilot_grading_scale,
    )

    # Prerequisites: CS201 requires CS101
    cs201.prerequisites.add(cs101)

    # Offerings
    o_cs101_a = CourseOffering.objects.create(
        course=cs101,
        term=term,
        section="01",
        instructor=pilot_users["instructor1"],
        status="open",
        capacity=30,
        schedule_days="MWF",
        schedule_start_time="09:00",
        schedule_end_time="10:00",
        location="Room 101",
    )
    o_cs201_a = CourseOffering.objects.create(
        course=cs201,
        term=term,
        section="01",
        instructor=pilot_users["instructor1"],
        status="open",
        capacity=25,
        schedule_days="MWF",
        schedule_start_time="10:00",
        schedule_end_time="11:00",
        location="Room 102",
    )
    o_math101_a = CourseOffering.objects.create(
        course=math101,
        term=term,
        section="01",
        instructor=pilot_users["instructor2"],
        status="open",
        capacity=30,
        schedule_days="TuTh",
        schedule_start_time="09:00",
        schedule_end_time="10:30",
        location="Room 201",
    )
    o_eng101_a = CourseOffering.objects.create(
        course=eng101,
        term=term,
        section="01",
        instructor=pilot_users["instructor2"],
        status="open",
        capacity=25,
        schedule_days="MWF",
        schedule_start_time="14:00",
        schedule_end_time="15:00",
        location="Room 301",
    )

    # Add modules to CS101
    for i, title in enumerate(
        ["Python Basics", "Control Flow", "Functions", "Data Structures Intro"]
    ):
        mod = CourseModule.objects.create(
            course=cs101,
            title=title,
            order=i,
            is_published=True,
        )
        ContentItem.objects.create(
            module=mod,
            title=f"{title} — Lecture Notes",
            content_type="rich_text",
            order=0,
            body="<p>Lecture content here.</p>",
            is_published=True,
        )

    return {
        "cs101": cs101,
        "cs201": cs201,
        "math101": math101,
        "eng101": eng101,
        "o_cs101": o_cs101_a,
        "o_cs201": o_cs201_a,
        "o_math101": o_math101_a,
        "o_eng101": o_eng101_a,
    }


# ── TG-2.1: Institutional Data Model ─────────────────────────────────────────


class TestInstitutionalModel:
    """Verify institutional hierarchy creation and validation."""

    def test_institution_created(self, pilot_institution):
        assert pilot_institution["institution"].name == "Pilot University"
        assert pilot_institution["institution"].short_name == "PU"

    def test_departments_nested_under_institution(self, pilot_institution):
        cs = pilot_institution["cs_dept"]
        assert cs.institution == pilot_institution["institution"]
        assert cs.code == "CS"

    def test_program_validates_credit_totals(self, pilot_program):
        assert pilot_program.total_credits_required == 120
        assert pilot_program.core_credits_required == 75
        assert pilot_program.elective_credits_required == 45
        # Should not raise
        pilot_program.clean()

    def test_term_validates_date_ordering(self, pilot_session_and_term):
        term = pilot_session_and_term["term"]
        term.clean()  # should not raise
        assert term.is_registration_open is True
        assert term.can_add_courses is True

    def test_grading_scale_created(self, pilot_grading_scale):
        assert pilot_grading_scale.scale_type == "letter"
        points = GradePoint.objects.filter(grading_scale=pilot_grading_scale)
        assert points.count() == 11  # A through F
        assert points.filter(letter_grade="A").exists()


# ── TG-2.2: Course Catalog ────────────────────────────────────────────────────


class TestCourseCatalog:
    """Verify course CRUD, prerequisites, offerings, and versioning."""

    def test_courses_created_with_departments(self, pilot_courses_and_offerings):
        cs101 = pilot_courses_and_offerings["cs101"]
        assert cs101.code == "CS101"
        assert cs101.department.code == "CS"

    def test_prerequisites_enforced(self, pilot_courses_and_offerings):
        cs201 = pilot_courses_and_offerings["cs201"]
        prereqs = cs201.prerequisites.all()
        assert prereqs.count() == 1
        assert prereqs.first().code == "CS101"

    def test_offerings_have_capacity_and_schedule(self, pilot_courses_and_offerings):
        offering = pilot_courses_and_offerings["o_cs101"]
        assert offering.capacity == 30
        assert offering.schedule_days == "MWF"
        assert offering.status == "open"

    def test_course_modules_and_content_items(self, pilot_courses_and_offerings):
        cs101 = pilot_courses_and_offerings["cs101"]
        modules = cs101.modules.filter(is_published=True)
        assert modules.count() == 4
        mod = modules.first()
        items = mod.content_items.filter(is_published=True)
        assert items.count() == 1
        assert items.first().content_type == "rich_text"

    def test_course_version_creation(self, pilot_courses_and_offerings):
        from academic.models.course import CourseVersion

        cs101 = pilot_courses_and_offerings["cs101"]
        version = CourseVersion.objects.create(
            course=cs101,
            version_number=1,
            state="draft",
            snapshot={"title": cs101.title, "credits": cs101.credits},
        )
        assert version.state == "draft"
        version.transition("review", None)
        assert version.state == "review"


# ── TG-2.3: Enrollment ────────────────────────────────────────────────────────


class TestEnrollmentLifecycle:
    """Verify full enrollment flow: add, business rules, drop, audit trail."""

    def test_enroll_student_in_offering(self, pilot_users, pilot_courses_and_offerings):
        service = EnrollmentService()
        enrollment = service.enroll_student(
            student=pilot_users["students"][0],
            course_offering=pilot_courses_and_offerings["o_cs101"],
            actor=pilot_users["admin"],
            source="self",
        )
        assert enrollment.status == "active"
        assert enrollment.enrollment_source == "self"

    def test_enrollment_audit_trail(self, pilot_users, pilot_courses_and_offerings):
        service = EnrollmentService()
        enrollment = service.enroll_student(
            student=pilot_users["students"][1],
            course_offering=pilot_courses_and_offerings["o_cs101"],
            actor=pilot_users["admin"],
        )
        audits = EnrollmentAudit.objects.filter(enrollment=enrollment)
        assert audits.count() >= 1
        assert audits.first().action == "enrolled"

    def test_capacity_enforced(
        self, pilot_users, pilot_courses_and_offerings, pilot_session_and_term
    ):
        """Enrollment fails when offering is at capacity."""
        term = pilot_session_and_term["term"]
        cs101 = pilot_courses_and_offerings["cs101"]
        full_offering = CourseOffering.objects.create(
            course=cs101,
            term=term,
            section="FULL",
            capacity=0,
            status="open",
        )
        service = EnrollmentService()
        with pytest.raises(ValueError, match="full"):
            service.enroll_student(
                student=pilot_users["students"][0],
                course_offering=full_offering,
                actor=pilot_users["admin"],
            )

    def test_duplicate_enrollment_prevented(self, pilot_users, pilot_courses_and_offerings):
        service = EnrollmentService()
        student = pilot_users["students"][2]
        offering = pilot_courses_and_offerings["o_cs101"]
        service.enroll_student(
            student=student,
            course_offering=offering,
            actor=pilot_users["admin"],
        )
        with pytest.raises(ValueError, match="Already enrolled"):
            service.enroll_student(
                student=student,
                course_offering=offering,
                actor=pilot_users["admin"],
            )

    def test_drop_enrollment(self, pilot_users, pilot_courses_and_offerings):
        service = EnrollmentService()
        student = pilot_users["students"][3]
        offering = pilot_courses_and_offerings["o_cs101"]
        enrollment = service.enroll_student(
            student=student,
            course_offering=offering,
            actor=pilot_users["admin"],
        )
        dropped = service.drop_enrollment(
            enrollment=enrollment,
            actor=pilot_users["admin"],
            reason="Test",
        )
        assert dropped.status == "dropped"
        assert dropped.dropped_at is not None

    def test_add_drop_request_workflow(self, pilot_users, pilot_courses_and_offerings):
        """Full add/drop request: create → approve → execute."""
        student = pilot_users["students"][4]
        offering = pilot_courses_and_offerings["o_cs101"]
        admin = pilot_users["admin"]

        # Create add request
        request_obj = AddDropRequest.objects.create(
            student=student,
            course_offering=offering,
            request_type="add",
            status="pending",
        )
        assert request_obj.status == "pending"

        # Approve
        service = EnrollmentService()
        service.process_add_drop_request(
            request_obj=request_obj,
            actor=admin,
            action="approve",
        )
        assert request_obj.status == "approved"

        # Verify enrollment created
        enrollment = Enrollment.objects.get(
            student=student,
            course_offering=offering,
        )
        assert enrollment.status == "active"

    def test_add_drop_request_deny(self, pilot_users, pilot_courses_and_offerings):
        student = pilot_users["students"][5]
        offering = pilot_courses_and_offerings["o_cs101"]
        admin = pilot_users["admin"]

        request_obj = AddDropRequest.objects.create(
            student=student,
            course_offering=offering,
            request_type="add",
            status="pending",
        )
        service = EnrollmentService()
        service.process_add_drop_request(
            request_obj=request_obj,
            actor=admin,
            action="deny",
        )
        assert request_obj.status == "denied"

        # Verify no enrollment created
        assert not Enrollment.objects.filter(
            student=student,
            course_offering=offering,
        ).exists()

    def test_bulk_enrollment_scenario(self, pilot_users, pilot_courses_and_offerings):
        """Enroll 10 students across 4 offerings — pilot-like scenario."""
        service = EnrollmentService()
        offerings = [
            pilot_courses_and_offerings["o_cs101"],
            pilot_courses_and_offerings["o_math101"],
            pilot_courses_and_offerings["o_eng101"],
        ]
        count = 0
        for student in pilot_users["students"]:
            for offering in offerings:
                try:
                    service.enroll_student(
                        student=student,
                        course_offering=offering,
                        actor=pilot_users["admin"],
                    )
                    count += 1
                except ValueError:
                    pass  # duplicate if re-run
        assert count > 0
        assert Enrollment.objects.filter(status="active").count() >= count


# ── TG-2.4: Gradebook ─────────────────────────────────────────────────────────


class TestGradebookLifecycle:
    """Verify assessment → scoring → calculation → publication → correction."""

    @pytest.fixture
    def assessed_offering(self, pilot_courses_and_offerings):
        """Create assessment components for CS101."""
        offering = pilot_courses_and_offerings["o_cs101"]
        components = [
            ("Homework", 100, 30),
            ("Midterm Exam", 100, 30),
            ("Final Exam", 100, 40),
        ]
        comps = []
        for i, (name, max_score, weight) in enumerate(components):
            comps.append(
                AssessmentComponent.objects.create(
                    course_offering=offering,
                    name=name,
                    max_score=Decimal(max_score),
                    weight=Decimal(weight),
                    order=i,
                )
            )
        return {"offering": offering, "components": comps}

    def test_score_entry_and_calculation(self, pilot_users, assessed_offering):
        """Enter scores and verify weighted grade calculation."""
        student = pilot_users["students"][0]
        comps = assessed_offering["components"]

        # Enter scores: 85/100 homework (30%), 78/100 midterm (30%), 92/100 final (40%)
        scores = [
            (comps[0], Decimal("85")),  # Homework
            (comps[1], Decimal("78")),  # Midterm
            (comps[2], Decimal("92")),  # Final
        ]
        for comp, score in scores:
            ScoreEntry.objects.create(
                student=student,
                component=comp,
                earned_score=score,
                status="graded",
            )

        # Calculate
        result = GradeCalculator.from_scores_for_student(
            course_offering_id=assessed_offering["offering"].id,
            student_id=student.id,
        )
        # Expected: (85/100 * 30) + (78/100 * 30) + (92/100 * 40)
        # = (0.85 * 30) + (0.78 * 30) + (0.92 * 40)
        # = 25.5 + 23.4 + 36.8 = 85.70
        assert result["total"] == Decimal("85.70")
        assert result["components_counted"] == 3

    def test_missing_score_treated_as_zero(self, pilot_users, assessed_offering):
        """Missing submissions count as 0 in calculation."""
        student = pilot_users["students"][1]
        comps = assessed_offering["components"]

        ScoreEntry.objects.create(
            student=student,
            component=comps[0],
            earned_score=Decimal("90"),
            status="graded",
        )
        ScoreEntry.objects.create(
            student=student,
            component=comps[1],
            status="missing",  # no submission
        )
        ScoreEntry.objects.create(
            student=student,
            component=comps[2],
            earned_score=Decimal("80"),
            status="graded",
        )

        result = GradeCalculator.from_scores_for_student(
            course_offering_id=assessed_offering["offering"].id,
            student_id=student.id,
        )
        # (90/100 * 30) + (0/100 * 30) + (80/100 * 40)
        # = 27.0 + 0 + 32.0 = 59.00
        assert result["total"] == Decimal("59.00")

    def test_excused_component_excluded(self, pilot_users, assessed_offering):
        """Excused/exempt components are excluded from calculation."""
        student = pilot_users["students"][2]
        comps = assessed_offering["components"]

        ScoreEntry.objects.create(
            student=student,
            component=comps[0],
            earned_score=Decimal("80"),
            status="graded",
        )
        ScoreEntry.objects.create(
            student=student,
            component=comps[1],
            status="excused",
        )
        ScoreEntry.objects.create(
            student=student,
            component=comps[2],
            earned_score=Decimal("90"),
            status="graded",
        )

        result = GradeCalculator.from_scores_for_student(
            course_offering_id=assessed_offering["offering"].id,
            student_id=student.id,
        )
        # Midterm excused: only homework (30%) and final (40%) count
        # (80/100 * 30) + (90/100 * 40) = 24 + 36 = 60
        # But these are computed out of only 70% weight total.
        # Our formula: components sum to their weighted contributions.
        # With excused excluded: 24 + 36 = 60.00 out of 70.00 effective.
        # The GradeCalculator returns raw total, so 60.00
        assert result["total"] == Decimal("60.00")
        assert result["components_excluded"] == 1

    def test_grade_publication_and_correction(
        self, pilot_users, assessed_offering, pilot_grading_scale
    ):
        """Publish a grade, then correct it — verify audit trail."""
        student = pilot_users["students"][0]
        admin = pilot_users["admin"]
        offering = assessed_offering["offering"]

        # Publish
        result = GradeCalculator.from_scores_for_student(
            course_offering_id=offering.id,
            student_id=student.id,
        )
        grade = GradeRecord.objects.create(
            student=student,
            course_offering=offering,
            total_score=result["total"],
            letter_grade="B",
            state="draft",
            version=1,
            calculation_breakdown=result,
        )
        grade.publish(published_by=admin)
        assert grade.state == "published"
        assert grade.published_at is not None

        # Correction
        corrected = grade.correct(
            new_total_score=Decimal("88.00"),
            new_letter_grade="B+",
            authorized_by=admin,
            reason="Homework was regraded.",
        )
        assert corrected.state == "published"
        assert corrected.total_score == Decimal("88.00")
        assert corrected.letter_grade == "B+"
        assert corrected.corrected_from == grade

        # Original marked as corrected
        grade.refresh_from_db()
        assert grade.state == "corrected"

    def test_published_grades_not_silently_alterable(self, pilot_users, assessed_offering):
        """QA-GATE-2.3: Published grade cannot be modified directly."""
        student = pilot_users["students"][0]
        offering = assessed_offering["offering"]
        admin = pilot_users["admin"]

        grade = GradeRecord.objects.create(
            student=student,
            course_offering=offering,
            total_score=Decimal("75.00"),
            letter_grade="C",
            state="draft",
            version=1,
        )
        grade.publish(published_by=admin)
        assert grade.state == "published"

        # Direct modification should fail
        grade.total_score = Decimal("95.00")
        with pytest.raises(Exception):
            # publish() validates state
            grade.publish(published_by=admin)


# ── TG-2.5: Student Experience ────────────────────────────────────────────────


class TestStudentExperience:
    """Verify student dashboard, transcript, and calendar."""

    @pytest.fixture
    def assessed_offering(self, pilot_courses_and_offerings):
        """Create assessment components for CS101 (shared across student tests)."""
        offering = pilot_courses_and_offerings["o_cs101"]
        components = [
            ("Homework", 100, 30),
            ("Midterm Exam", 100, 30),
            ("Final Exam", 100, 40),
        ]
        comps = []
        for i, (name, max_score, weight) in enumerate(components):
            comps.append(
                AssessmentComponent.objects.create(
                    course_offering=offering,
                    name=name,
                    max_score=Decimal(max_score),
                    weight=Decimal(weight),
                    order=i,
                )
            )
        return {"offering": offering, "components": comps}

    def test_dashboard_service(self, pilot_users, pilot_courses_and_offerings):
        """Student dashboard returns enrolled courses and grades."""
        from academic.services.student_service import StudentDashboardService

        # Enroll student
        service = EnrollmentService()
        student = pilot_users["students"][5]  # Student6 (0-indexed)
        service.enroll_student(
            student=student,
            course_offering=pilot_courses_and_offerings["o_cs101"],
            actor=pilot_users["admin"],
        )

        dashboard = StudentDashboardService.get_dashboard(student)
        assert "Student6" in dashboard["student_name"]
        assert len(dashboard["active_courses"]) >= 1
        assert dashboard["active_courses"][0]["course_code"] == "CS101"

    def test_transcript_generation(
        self, pilot_users, pilot_courses_and_offerings, assessed_offering, pilot_grading_scale
    ):
        """Transcript PDF generates without error for a student with grades."""
        from academic.services.student_service import TranscriptService

        student = pilot_users["students"][0]
        admin = pilot_users["admin"]

        # Enter scores for student in CS101
        comps = assessed_offering["components"]
        for comp, score in [
            (comps[0], Decimal("88")),
            (comps[1], Decimal("82")),
            (comps[2], Decimal("91")),
        ]:
            ScoreEntry.objects.get_or_create(
                student=student,
                component=comp,
                defaults={"earned_score": score, "status": "graded"},
            )

        # Calculate and publish grade
        result = GradeCalculator.from_scores_for_student(
            course_offering_id=assessed_offering["offering"].id,
            student_id=student.id,
        )
        grade = GradeRecord.objects.create(
            student=student,
            course_offering=assessed_offering["offering"],
            total_score=result["total"],
            letter_grade="B+",
            state="draft",
            version=1,
        )
        grade.publish(published_by=admin, grading_scale=pilot_grading_scale)

        # Generate PDF
        pdf = TranscriptService.generate_pdf(student)
        assert pdf is not None
        assert len(pdf) > 0
        assert pdf.startswith(b"%PDF")

    def test_csv_grade_export(self, pilot_users, assessed_offering, pilot_grading_scale):
        """CSV grade export for a student."""
        from academic.services.student_service import TranscriptService

        student = pilot_users["students"][1]
        admin = pilot_users["admin"]

        # Create a grade
        comps = assessed_offering["components"]
        for comp, score in [
            (comps[0], Decimal("75")),
            (comps[1], Decimal("68")),
            (comps[2], Decimal("72")),
        ]:
            ScoreEntry.objects.get_or_create(
                student=student,
                component=comp,
                defaults={"earned_score": score, "status": "graded"},
            )
        result = GradeCalculator.from_scores_for_student(
            course_offering_id=assessed_offering["offering"].id,
            student_id=student.id,
        )
        grade = GradeRecord.objects.create(
            student=student,
            course_offering=assessed_offering["offering"],
            total_score=result["total"],
            letter_grade="C+",
            state="draft",
            version=1,
        )
        grade.publish(published_by=admin, grading_scale=pilot_grading_scale)

        buffer = TranscriptService.generate_csv(student)
        csv_content = buffer.getvalue()
        assert "Course Code" in csv_content
        assert "CS101" in csv_content
        assert "C+" in csv_content

    def test_calendar_event_creation(self, pilot_courses_and_offerings, pilot_users):
        """Calendar events can be created and scoped."""
        event = CalendarEvent.objects.create(
            title="Midterm Exam — CS101",
            description="Midterm exam for CS101.",
            event_type="exam",
            color="#ef4444",
            start_datetime=timezone.now() + timedelta(days=30),
            end_datetime=timezone.now() + timedelta(days=30, hours=2),
            tenant_wide=False,
            course_offering=pilot_courses_and_offerings["o_cs101"],
            target_role="student",
            created_by=pilot_users["instructor1"],
        )
        assert event.event_type == "exam"
        assert event.to_ical_dict()["summary"] == "Midterm Exam — CS101"
        assert event.course_offering is not None

    def test_ical_export(self, pilot_courses_and_offerings, pilot_users):
        """iCal feed generation includes events."""
        from academic.api.calendar_views import _generate_ical

        event1 = CalendarEvent.objects.create(
            title="Final Exams Week",
            event_type="exam",
            color="#ef4444",
            start_datetime=timezone.now() + timedelta(days=90),
            end_datetime=timezone.now() + timedelta(days=97),
            tenant_wide=True,
            all_day=True,
            created_by=pilot_users["admin"],
        )
        event2 = CalendarEvent.objects.create(
            title="CS101 Final",
            event_type="exam",
            color="#f97316",
            start_datetime=timezone.now() + timedelta(days=92),
            end_datetime=timezone.now() + timedelta(days=92, hours=3),
            tenant_wide=False,
            course_offering=pilot_courses_and_offerings["o_cs101"],
            created_by=pilot_users["instructor1"],
        )

        ical_text = _generate_ical([event1, event2])
        assert "BEGIN:VCALENDAR" in ical_text
        assert "Final Exams Week" in ical_text
        assert "CS101 Final" in ical_text
        assert "END:VCALENDAR" in ical_text


# ── End-to-End Lifecycle Test ─────────────────────────────────────────────────


class TestEndToEndLifecycle:
    """QA-GATE-2.1: Full academic lifecycle with pilot data."""

    def test_full_lifecycle(
        self,
        pilot_users,
        pilot_institution,
        pilot_program,
        pilot_grading_scale,
        pilot_session_and_term,
        pilot_courses_and_offerings,
    ):
        """
        Complete flow:
        1. Institution → Department → Program → Grading Scale ✓
        2. Session → Term → Courses → Offerings with instructors ✓
        3. Enroll 5 students across 3 courses ✓
        4. Create assessment components, enter scores ✓
        5. Calculate grades, publish, correct one ✓
        6. Verify audit trails exist ✓
        """
        # 1-2. Structural integrity — scoped to the pilot's institution,
        # NOT global table counts. This test was written when it ran alone
        # against an empty schema; against the seeded `test` schema (which
        # the nightly full-tree run shares) an unscoped count() sees the
        # demo's rows too and fails on whatever ran before it. Same lesson
        # as TEST_FINDINGS.md §6v: an assertion over a whole shared table
        # belongs to whoever ran last, not to this test.
        pilot_inst = pilot_institution["institution"]
        assert Institution.objects.filter(pk=pilot_inst.pk).count() == 1
        assert Program.objects.filter(institution=pilot_inst).count() == 1
        assert GradingScale.objects.filter(institution=pilot_inst).count() >= 1
        assert Course.objects.filter(institution=pilot_inst).count() == 4
        assert CourseOffering.objects.filter(course__institution=pilot_inst).count() == 4
        assert Term.objects.filter(session__institution=pilot_inst).count() == 1

        # 3. Enroll 5 students in CS101, CS201, MATH101
        service = EnrollmentService()
        students = pilot_users["students"][:5]
        offerings = [
            pilot_courses_and_offerings["o_cs101"],
            pilot_courses_and_offerings["o_math101"],
            pilot_courses_and_offerings["o_eng101"],
        ]
        for student in students:
            for offering in offerings:
                with contextlib.suppress(ValueError):
                    service.enroll_student(
                        student=student,
                        course_offering=offering,
                        actor=pilot_users["admin"],
                    )

        active = Enrollment.objects.filter(status="active").count()
        assert active >= 5

        # 4. Assessment: add 3 components per CS101, enter scores for 5 students
        o_cs101 = pilot_courses_and_offerings["o_cs101"]
        comps = []
        for i, (name, max_s, weight) in enumerate(
            [
                ("Homework", 100, 30),
                ("Midterm", 100, 30),
                ("Final Exam", 100, 40),
            ]
        ):
            comps.append(
                AssessmentComponent.objects.create(
                    course_offering=o_cs101,
                    name=name,
                    max_score=Decimal(max_s),
                    weight=Decimal(weight),
                    order=i,
                )
            )

        for student in students:
            for comp, score in [
                (comps[0], Decimal("85")),
                (comps[1], Decimal("78")),
                (comps[2], Decimal("90")),
            ]:
                ScoreEntry.objects.create(
                    student=student,
                    component=comp,
                    earned_score=score,
                    status="graded",
                )

        assert ScoreEntry.objects.filter(component__in=comps).count() == 15
        # 5 students × 3 components

        # 5. Calculate and publish grades
        for student in students:
            result = GradeCalculator.from_scores_for_student(
                course_offering_id=o_cs101.id,
                student_id=student.id,
            )
            grade = GradeRecord.objects.create(
                student=student,
                course_offering=o_cs101,
                total_score=result["total"],
                letter_grade="B",
                state="draft",
                version=1,
                calculation_breakdown=result,
            )
            grade.publish(published_by=pilot_users["admin"], grading_scale=pilot_grading_scale)

        # Scoped to the offering: the shared schema carries demo grades, so
        # a global `state == "published"` count belongs to whoever ran last.
        published = GradeRecord.objects.filter(
            course_offering=o_cs101,
            student__in=[s.pk for s in students],
            state="published",
        )
        assert published.count() == 5

        # Correct one grade
        grade = GradeRecord.objects.filter(
            student=students[0],
            course_offering=o_cs101,
        ).latest("version")
        corrected = grade.correct(
            new_total_score=Decimal("92.00"),
            new_letter_grade="A-",
            authorized_by=pilot_users["admin"],
            reason="Regrade request.",
        )
        assert corrected.state == "published"
        assert corrected.corrected_from == grade
        grade.refresh_from_db()
        assert grade.state == "corrected"

        # 6. Audit trail verification
        assert EnrollmentAudit.objects.count() > 0
        assert GradeRecord.objects.count() >= 6  # 5 originals + 1 correction

        # Enrollment counts per offering
        for offering_id in [o_cs101.id]:
            count = Enrollment.objects.filter(
                course_offering_id=offering_id,
                status="active",
            ).count()
            assert count > 0

        # Verify grade calculation is reproducible
        result1 = GradeCalculator.from_scores_for_student(
            course_offering_id=o_cs101.id,
            student_id=students[0].id,
        )
        result2 = GradeCalculator.from_scores_for_student(
            course_offering_id=o_cs101.id,
            student_id=students[0].id,
        )
        assert result1["total"] == result2["total"]
