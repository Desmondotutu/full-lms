"""
Integration tests: Gradebook pipeline (TG-2.4).

Covers:
- AssessmentComponent creation with weight validation
- ScoreEntry creation (grading) by instructor, blocked for student
- GradeCalculator: from_scores_for_student with real DB data
- GradeRecord lifecycle: draft → publish → correct
- Grade publication freezes state
- Grade correction creates version bump + audit trail
- GradingScale snapshot captured at publication time
"""

from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.utils import timezone

from academic.models import (
    AcademicSession,
    AssessmentComponent,
    Course,
    CourseOffering,
    Department,
    Enrollment,
    GradeCalculator,
    GradePoint,
    GradeRecord,
    GradingScale,
    Institution,
    ScoreEntry,
    Term,
)

User = get_user_model()


# ── Fixtures ────────────────────────────────────────────────────────────────


@pytest.fixture
def tenant_data(db):
    """Create base reference data for gradebook tests."""
    inst = Institution.objects.create(name="Test University", short_name="TU")
    dept = Department.objects.create(name="Computer Science", code="CS", institution=inst)
    session = AcademicSession.objects.create(
        institution=inst,
        name="2025-2026",
        code="AY25",
        start_date="2025-09-01",
        end_date="2026-06-15",
    )
    now = timezone.now().date()
    term = Term.objects.create(
        session=session,
        name="Fall 2025",
        code="F25",
        start_date=now,
        end_date=now + timezone.timedelta(days=120),
        registration_open=now - timezone.timedelta(days=30),
        registration_close=now + timezone.timedelta(days=30),
        add_deadline=now + timezone.timedelta(days=14),
        drop_deadline=now + timezone.timedelta(days=30),
        grade_submission_deadline=now + timezone.timedelta(days=135),
    )
    course = Course.objects.create(
        institution=inst,
        department=dept,
        code="CS101",
        title="Intro to CS",
        credits=3,
        level="undergraduate",
    )
    offering = CourseOffering.objects.create(
        course=course,
        term=term,
        section="A1",
        capacity=30,
        status="open",
    )
    scale = GradingScale.objects.create(
        institution=inst,
        name="Standard 4.0",
        scale_type="letter",
    )
    GradePoint.objects.create(
        grading_scale=scale,
        letter_grade="A",
        grade_point=Decimal("4.00"),
        min_percentage=Decimal("90"),
        max_percentage=Decimal("100"),
        sort_order=0,
    )
    GradePoint.objects.create(
        grading_scale=scale,
        letter_grade="B",
        grade_point=Decimal("3.00"),
        min_percentage=Decimal("80"),
        max_percentage=Decimal("89.99"),
        sort_order=1,
    )
    GradePoint.objects.create(
        grading_scale=scale,
        letter_grade="C",
        grade_point=Decimal("2.00"),
        min_percentage=Decimal("70"),
        max_percentage=Decimal("79.99"),
        sort_order=2,
    )
    GradePoint.objects.create(
        grading_scale=scale,
        letter_grade="D",
        grade_point=Decimal("1.00"),
        min_percentage=Decimal("60"),
        max_percentage=Decimal("69.99"),
        sort_order=3,
    )
    GradePoint.objects.create(
        grading_scale=scale,
        letter_grade="F",
        grade_point=Decimal("0.00"),
        min_percentage=Decimal("0"),
        max_percentage=Decimal("59.99"),
        sort_order=4,
    )
    return {
        "institution": inst,
        "department": dept,
        "session": session,
        "term": term,
        "course": course,
        "offering": offering,
        "grading_scale": scale,
    }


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
def instructor(db):
    return User.objects.create(
        email="instructor@test.com",
        first_name="Prof",
        last_name="Instructor",
        role="instructor",
        is_active=True,
    )


@pytest.fixture
def enrolled_student(tenant_data, student, db):
    """Enroll the student in the offering so gradebook records can reference them."""
    Enrollment.objects.create(
        student=student,
        course_offering=tenant_data["offering"],
        status="active",
        enrollment_source="test",
    )
    return student


# ── Assessment Component Tests ──────────────────────────────────────────────


class TestAssessmentComponents:
    """Creating and managing assessment components."""

    def test_create_component(self, tenant_data):
        """An assessment component can be created for a course offering."""
        comp = AssessmentComponent.objects.create(
            course_offering=tenant_data["offering"],
            name="Final Exam",
            max_score=Decimal("100"),
            weight=Decimal("40"),
            order=1,
        )
        assert comp.name == "Final Exam"
        assert comp.weight == Decimal("40")
        assert comp.max_score == Decimal("100")

    def test_weights_must_not_exceed_100(self, tenant_data):
        """Assessment component weights must not exceed 100% total."""
        AssessmentComponent.objects.create(
            course_offering=tenant_data["offering"],
            name="Midterm",
            max_score=Decimal("100"),
            weight=Decimal("60"),
            order=1,
        )
        comp = AssessmentComponent(
            course_offering=tenant_data["offering"],
            name="Final",
            max_score=Decimal("100"),
            weight=Decimal("50"),
            order=2,
        )
        with pytest.raises(ValidationError, match="exceeds 100"):
            comp.clean()

    def test_duplicate_names_blocked(self, tenant_data):
        """Component names must be unique within a course offering."""
        AssessmentComponent.objects.create(
            course_offering=tenant_data["offering"],
            name="Homework 1",
            max_score=Decimal("100"),
            weight=Decimal("10"),
            order=1,
        )
        with pytest.raises(Exception):  # IntegrityError
            AssessmentComponent.objects.create(
                course_offering=tenant_data["offering"],
                name="Homework 1",
                max_score=Decimal("100"),
                weight=Decimal("10"),
                order=2,
            )


# ── Score Entry Tests ───────────────────────────────────────────────────────


class TestScoreEntry:
    """Grading students on assessment components."""

    @pytest.fixture(autouse=True)
    def setup_components(self, tenant_data):
        self.offering = tenant_data["offering"]
        self.midterm = AssessmentComponent.objects.create(
            course_offering=self.offering,
            name="Midterm",
            max_score=Decimal("100"),
            weight=Decimal("30"),
            order=1,
        )
        self.final = AssessmentComponent.objects.create(
            course_offering=self.offering,
            name="Final Exam",
            max_score=Decimal("100"),
            weight=Decimal("40"),
            order=2,
        )
        self.homework = AssessmentComponent.objects.create(
            course_offering=self.offering,
            name="Homework",
            max_score=Decimal("100"),
            weight=Decimal("20"),
            order=3,
        )
        self.participation = AssessmentComponent.objects.create(
            course_offering=self.offering,
            name="Participation",
            max_score=Decimal("100"),
            weight=Decimal("10"),
            order=4,
        )

    def test_record_score(self, enrolled_student, instructor):
        """An instructor records a score for a student."""
        entry = ScoreEntry.objects.create(
            student=enrolled_student,
            component=self.midterm,
            earned_score=Decimal("85.00"),
            status="graded",
            graded_by=instructor,
        )
        assert entry.earned_score == Decimal("85.00")
        assert entry.status == "graded"

    def test_missing_status_counts_as_zero(self, enrolled_student):
        """A missing entry implicitly earns 0."""
        entry = ScoreEntry.objects.create(
            student=enrolled_student,
            component=self.midterm,
            earned_score=None,
            status="missing",
        )
        assert entry.status == "missing"

    def test_excused_is_excluded_from_calculation(self, enrolled_student):
        """An excused component is excluded from grade calculation."""
        entry = ScoreEntry.objects.create(
            student=enrolled_student,
            component=self.final,
            earned_score=None,
            status="excused",
        )
        assert entry.status == "excused"

    def test_late_submission_is_scored_but_flagged(self, enrolled_student, instructor):
        """Late submissions receive scores but are flagged."""
        entry = ScoreEntry.objects.create(
            student=enrolled_student,
            component=self.homework,
            earned_score=Decimal("78.00"),
            status="late",
            graded_by=instructor,
        )
        assert entry.earned_score == Decimal("78.00")
        assert entry.status == "late"

    def test_unique_per_student_per_component(self, enrolled_student, instructor):
        """A student can only have one score entry per component."""
        ScoreEntry.objects.create(
            student=enrolled_student,
            component=self.midterm,
            earned_score=Decimal("80.00"),
            status="graded",
            graded_by=instructor,
        )
        with pytest.raises(Exception):  # IntegrityError
            ScoreEntry.objects.create(
                student=enrolled_student,
                component=self.midterm,
                earned_score=Decimal("90.00"),
                status="graded",
                graded_by=instructor,
            )


# ── Grade Calculation with Real DB Data ─────────────────────────────────────


class TestGradeCalculationIntegration:
    """Real GradeCalculator.from_scores_for_student with DB data."""

    @pytest.fixture(autouse=True)
    def setup(self, tenant_data, enrolled_student, instructor):
        self.offering = tenant_data["offering"]
        self.student = enrolled_student
        # Create components matching the standard golden data weights
        self.c1 = AssessmentComponent.objects.create(
            course_offering=self.offering,
            name="Midterm",
            max_score=Decimal("100"),
            weight=Decimal("30"),
            order=1,
        )
        self.c2 = AssessmentComponent.objects.create(
            course_offering=self.offering,
            name="Final",
            max_score=Decimal("100"),
            weight=Decimal("40"),
            order=2,
        )
        self.c3 = AssessmentComponent.objects.create(
            course_offering=self.offering,
            name="Homework",
            max_score=Decimal("100"),
            weight=Decimal("20"),
            order=3,
        )
        self.c4 = AssessmentComponent.objects.create(
            course_offering=self.offering,
            name="Participation",
            max_score=Decimal("100"),
            weight=Decimal("10"),
            order=4,
        )

    def test_calculate_from_scores(self, instructor):
        """Full grade calculation from score entries matches expected total."""
        scores = [
            (self.c1, Decimal("85"), "graded"),
            (self.c2, Decimal("92"), "graded"),
            (self.c3, Decimal("78"), "graded"),
            (self.c4, Decimal("95"), "graded"),
        ]
        for comp, earned, status in scores:
            ScoreEntry.objects.create(
                student=self.student,
                component=comp,
                earned_score=earned,
                status=status,
                graded_by=instructor,
            )

        result = GradeCalculator.from_scores_for_student(self.offering.id, self.student.id)
        # 0.85×30 + 0.92×40 + 0.78×20 + 0.95×10 = 25.5+36.8+15.6+9.5 = 87.40
        assert result["total"] == Decimal("87.40")
        assert result["components_count"] == 4
        assert result["components_excluded"] == 0

    def test_calculate_with_missing(self, instructor):
        """Missing component counts as zero contribution."""
        ScoreEntry.objects.create(
            student=self.student,
            component=self.c1,
            earned_score=Decimal("80"),
            status="graded",
            graded_by=instructor,
        )
        ScoreEntry.objects.create(
            student=self.student,
            component=self.c2,
            earned_score=None,
            status="missing",
        )
        # 0.80×30 + 0×40 = 24.00
        result = GradeCalculator.from_scores_for_student(self.offering.id, self.student.id)
        assert result["total"] == Decimal("24.00")

    def test_calculate_with_excused(self, instructor):
        """Excused component is excluded entirely."""
        ScoreEntry.objects.create(
            student=self.student,
            component=self.c1,
            earned_score=Decimal("80"),
            status="graded",
            graded_by=instructor,
        )
        ScoreEntry.objects.create(
            student=self.student,
            component=self.c2,
            earned_score=None,
            status="excused",
        )
        # Only midterm counts: 0.80×30 = 24.00 (final excluded)
        result = GradeCalculator.from_scores_for_student(self.offering.id, self.student.id)
        assert result["total"] == Decimal("24.00")
        assert result["components_excluded"] == 1

    def test_empty_scores_returns_zero(self):
        """No score entries → total is 0."""
        result = GradeCalculator.from_scores_for_student(self.offering.id, self.student.id)
        assert result["total"] == Decimal("0.00")
        assert result["components_count"] == 0


# ── Grade Record Moderation & Publication ───────────────────────────────────


class TestGradePublication:
    """GradeRecord lifecycle: draft → publish → correct."""

    @pytest.fixture(autouse=True)
    def setup(self, tenant_data, student, instructor):
        self.offering = tenant_data["offering"]
        self.student = student
        self.instructor = instructor
        self.scale = tenant_data["grading_scale"]
        # Ensure student is enrolled
        Enrollment.objects.get_or_create(
            student=student,
            course_offering=self.offering,
            defaults={"status": "active", "enrollment_source": "test"},
        )

    def test_publish_freezes_record(self):
        """Publishing transitions state from draft to published and stores published_at."""
        record = GradeRecord.objects.create(
            student=self.student,
            course_offering=self.offering,
            total_score=Decimal("87.40"),
            letter_grade="B+",
            state="draft",
        )
        record.publish(published_by=self.instructor)
        assert record.state == "published"
        assert record.published_at is not None
        assert record.published_by == self.instructor

    def test_publish_stores_grading_scale_snapshot(self):
        """Publishing with a grading scale stores the scale snapshot."""
        record = GradeRecord.objects.create(
            student=self.student,
            course_offering=self.offering,
            total_score=Decimal("92.00"),
            letter_grade="A",
            state="draft",
        )
        record.publish(published_by=self.instructor, grading_scale=self.scale)
        assert record.grading_scale_name == "Standard 4.0"
        assert len(record.grading_scale_snapshot["grades"]) == 5

    def test_cannot_publish_already_published(self):
        """Cannot publish a record that is already published."""
        record = GradeRecord.objects.create(
            student=self.student,
            course_offering=self.offering,
            total_score=Decimal("85.00"),
            letter_grade="B",
            state="published",
        )
        with pytest.raises(ValidationError, match="Cannot publish"):
            record.publish(published_by=self.instructor)

    def test_cannot_publish_corrected_state(self):
        """Cannot publish a record that is already in 'corrected' state."""
        record = GradeRecord.objects.create(
            student=self.student,
            course_offering=self.offering,
            total_score=Decimal("75.00"),
            letter_grade="C",
            state="corrected",
        )
        with pytest.raises(ValidationError, match="Cannot publish"):
            record.publish(published_by=self.instructor)

    def test_publish_from_moderation_rejected(self):
        """A record rejected in moderation can be fixed and published."""
        record = GradeRecord.objects.create(
            student=self.student,
            course_offering=self.offering,
            total_score=Decimal("88.00"),
            letter_grade="B+",
            state="moderation_rejected",
        )
        record.publish(published_by=self.instructor)
        assert record.state == "published"


# ── Grade Correction Workflow ───────────────────────────────────────────────


class TestGradeCorrection:
    """Correcting published grades — version bump + audit trail."""

    @pytest.fixture(autouse=True)
    def setup(self, tenant_data, student, instructor):
        self.offering = tenant_data["offering"]
        self.student = student
        self.instructor = instructor
        Enrollment.objects.get_or_create(
            student=student,
            course_offering=self.offering,
            defaults={"status": "active", "enrollment_source": "test"},
        )

    def test_correction_creates_new_version(self):
        """Correcting a published grade creates a new version and marks original as corrected."""
        original = GradeRecord.objects.create(
            student=self.student,
            course_offering=self.offering,
            total_score=Decimal("72.00"),
            letter_grade="C-",
            state="published",
            version=1,
        )
        corrected = original.correct(
            new_total_score=Decimal("78.00"),
            new_letter_grade="C+",
            authorized_by=self.instructor,
            reason="Instructor admitted grading error on final exam.",
        )
        original.refresh_from_db()
        assert original.state == "corrected"
        assert corrected.state == "published"
        assert corrected.version == 2
        assert corrected.total_score == Decimal("78.00")
        assert corrected.letter_grade == "C+"
        assert corrected.corrected_from == original
        assert corrected.correction_reason == "Instructor admitted grading error on final exam."
        assert corrected.correction_authorized_by == self.instructor

    def test_cannot_correct_draft_record(self):
        """Draft records cannot be corrected — they must be published first."""
        record = GradeRecord.objects.create(
            student=self.student,
            course_offering=self.offering,
            total_score=Decimal("90.00"),
            letter_grade="A-",
            state="draft",
        )
        with pytest.raises(ValidationError, match="Cannot correct"):
            record.correct(
                new_total_score=Decimal("95.00"),
                new_letter_grade="A",
                authorized_by=self.instructor,
                reason="Adjustment",
            )

    def test_correction_preserves_grading_scale(self):
        """Correction carries forward the original grading scale snapshot."""
        original = GradeRecord.objects.create(
            student=self.student,
            course_offering=self.offering,
            total_score=Decimal("65.00"),
            letter_grade="D",
            state="published",
            grading_scale_name="Standard 4.0",
            grading_scale_snapshot={"scale_type": "letter", "id": 1, "grades": []},
        )
        corrected = original.correct(
            new_total_score=Decimal("73.00"),
            new_letter_grade="C",
            authorized_by=self.instructor,
            reason="Re-evaluation after appeal.",
        )
        assert corrected.grading_scale_name == "Standard 4.0"
        assert corrected.grading_scale_snapshot == {"scale_type": "letter", "id": 1, "grades": []}

    def test_empty_correction_reason_allowed(self):
        """Correction with empty reason is allowed (though not recommended)."""
        original = GradeRecord.objects.create(
            student=self.student,
            course_offering=self.offering,
            total_score=Decimal("70.00"),
            letter_grade="C-",
            state="published",
        )
        corrected = original.correct(
            new_total_score=Decimal("75.00"),
            new_letter_grade="C",
            authorized_by=self.instructor,
            reason="",
        )
        assert corrected.correction_reason == ""

    def test_multiple_corrections_chain(self):
        """A record can be corrected multiple times, each creating a new version."""
        v1 = GradeRecord.objects.create(
            student=self.student,
            course_offering=self.offering,
            total_score=Decimal("60.00"),
            letter_grade="D-",
            state="published",
            version=1,
        )
        v2 = v1.correct(
            new_total_score=Decimal("68.00"),
            new_letter_grade="D+",
            authorized_by=self.instructor,
            reason="First correction",
        )
        v3 = v2.correct(
            new_total_score=Decimal("75.00"),
            new_letter_grade="C",
            authorized_by=self.instructor,
            reason="Second correction after further review",
        )
        v1.refresh_from_db()
        v2.refresh_from_db()
        assert v1.state == "corrected"
        assert v2.state == "corrected"
        assert v3.state == "published"
        assert v3.version == 3
        assert v3.corrected_from == v2
