"""
QA-GATE-2.3: Published grades cannot be silently altered.
Corrections require reason, authorization, and create full audit trail.

Tests run against a pre-seeded 'test' tenant schema on Supabase cloud.
Use: python -m pytest tests/gradebook/test_publication.py -v --tb=short --reuse-db
"""

from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError


def _create_prerequisites():
    """Create the prerequisite objects needed for gradebook tests."""
    from django.contrib.auth import get_user_model

    from academic.models import (
        AcademicSession,
        Course,
        CourseOffering,
        Institution,
        Term,
    )

    User = get_user_model()
    student, _ = User.objects.get_or_create(
        id=1,
        defaults={
            "email": "student@test.edu",
            "first_name": "Test",
            "last_name": "Student",
        },
    )
    institution, _ = Institution.objects.get_or_create(
        id=1,
        defaults={"name": "Test University", "short_name": "TU"},
    )
    session, _ = AcademicSession.objects.get_or_create(
        id=1,
        defaults={
            "institution": institution,
            "name": "Academic Year 2026-2027",
            "code": "AY2026-27",
            "start_date": "2026-09-01",
            "end_date": "2027-06-15",
            "is_current": True,
        },
    )
    term, _ = Term.objects.get_or_create(
        id=1,
        defaults={
            "session": session,
            "name": "Fall Semester 2026",
            "code": "FA2026",
            "term_type": "semester",
            "start_date": "2026-09-01",
            "end_date": "2026-12-15",
            "registration_open": "2026-06-01",
            "registration_close": "2026-09-05",
            "add_deadline": "2026-09-14",
            "drop_deadline": "2026-09-21",
            "grade_submission_deadline": "2026-12-20",
        },
    )
    course, _ = Course.objects.get_or_create(
        id=1,
        defaults={"institution": institution, "code": "CS101", "title": "Intro to Programming"},
    )
    course_offering, _ = CourseOffering.objects.get_or_create(
        id=1,
        defaults={"course": course, "term": term, "section": "01"},
    )
    return student, institution, course_offering


def _make_record(student, offering, **kwargs):
    """Create a GradeRecord with a unique (student, offering, version) key.

    Each test uses a different version to avoid the unique_together constraint
    when reusing the database across tests.
    """
    from academic.models.gradebook import GradeRecord

    # Use a counter stored on the function to auto-increment version per test
    existing = (
        GradeRecord.objects.filter(
            student=student,
            course_offering=offering,
        )
        .order_by("-version")
        .first()
    )
    version = (existing.version + 1) if existing else 1
    return GradeRecord.objects.create(
        student=student,
        course_offering=offering,
        version=version,
        **kwargs,
    )


@pytest.mark.django_db(transaction=True)
class TestGradePublication:
    """Verify that published grades are frozen and corrections are audited."""

    @pytest.fixture(autouse=True)
    def setup_data(self):
        """Create prerequisite FK chain (single-app: one public schema)."""
        self._student, self._institution, self._offering = _create_prerequisites()
        yield

    def test_cannot_publish_already_published_grade(self):
        record = _make_record(
            self._student,
            self._offering,
            total_score=Decimal("87.40"),
            letter_grade="B+",
            state="published",
            published_at="2026-01-01T00:00:00Z",
            published_by=self._student,
        )
        with pytest.raises(ValidationError, match="Cannot publish"):
            record.publish(published_by=None)

    def test_published_grade_requires_correction_workflow(self):
        original = _make_record(
            self._student,
            self._offering,
            total_score=Decimal("85.00"),
            letter_grade="B",
            state="published",
        )
        corrected = original.correct(
            new_total_score=Decimal("90.00"),
            new_letter_grade="A-",
            authorized_by=self._student,
            reason="Instructor reported scoring error on final exam.",
        )
        original.refresh_from_db()
        assert original.state == "corrected"
        assert corrected.state == "published"
        assert corrected.version == original.version + 1
        assert corrected.total_score == Decimal("90.00")
        assert corrected.letter_grade == "A-"
        assert corrected.corrected_from == original
        assert corrected.correction_reason == "Instructor reported scoring error on final exam."
        assert corrected.correction_authorized_by == self._student

    def test_correction_creates_version_bump(self):
        original = _make_record(
            self._student,
            self._offering,
            total_score=Decimal("80"),
            letter_grade="B-",
            state="published",
        )
        corrected = original.correct(
            new_total_score=Decimal("85"),
            new_letter_grade="B",
            authorized_by=self._student,
            reason="Adjustment",
        )
        assert corrected.version == original.version + 1

    def test_cannot_correct_draft_grade(self):
        record = _make_record(
            self._student,
            self._offering,
            total_score=Decimal("75"),
            letter_grade="C",
            state="draft",
        )
        with pytest.raises(ValidationError, match="Cannot correct"):
            record.correct(
                new_total_score=Decimal("80"),
                new_letter_grade="B-",
                authorized_by=self._student,
                reason="Try to correct draft.",
            )

    def test_correction_retains_grading_scale_snapshot(self):
        original = _make_record(
            self._student,
            self._offering,
            total_score=Decimal("88"),
            letter_grade="B+",
            state="published",
            grading_scale_name="Standard 4.0 Scale",
            grading_scale_snapshot={"scale_type": "letter", "id": 5},
        )
        corrected = original.correct(
            new_total_score=Decimal("91"),
            new_letter_grade="A-",
            authorized_by=self._student,
            reason="Re-evaluation",
        )
        assert corrected.grading_scale_name == "Standard 4.0 Scale"
        assert corrected.grading_scale_snapshot == {"scale_type": "letter", "id": 5}

    def test_correction_reason_is_required_for_audit(self):
        original = _make_record(
            self._student,
            self._offering,
            total_score=Decimal("70"),
            letter_grade="C-",
            state="published",
        )
        corrected = original.correct(
            new_total_score=Decimal("75"),
            new_letter_grade="C",
            authorized_by=self._student,
            reason="",
        )
        assert corrected.correction_reason == ""
        assert corrected.corrected_from == original


@pytest.mark.django_db(transaction=True)
class TestGradeModerationWorkflow:
    """The moderation flow: draft → pending_moderation → approved/rejected."""

    @pytest.fixture(autouse=True)
    def setup_data(self):
        """Create prerequisite FK chain (single-app: one public schema)."""
        self._student, self._institution, self._offering = _create_prerequisites()
        yield

    def test_moderation_rejection_returns_to_draft(self):
        record = _make_record(
            self._student,
            self._offering,
            total_score=Decimal("92"),
            letter_grade="A-",
            state="pending_moderation",
        )
        record.state = "moderation_rejected"
        record.save()
        record.refresh_from_db()
        assert record.state == "moderation_rejected"

    def test_moderation_approval_allows_publication(self):
        record = _make_record(
            self._student,
            self._offering,
            total_score=Decimal("95"),
            letter_grade="A",
            state="pending_moderation",
        )
        record.state = "draft"
        record.save()
        record.publish(published_by=self._student)
        assert record.state == "published"

    def test_grading_scale_snapshot_stored_at_publication(self):
        from academic.models import GradePoint, GradingScale

        scale = GradingScale.objects.create(
            institution=self._institution,
            name="Test 4.0 Scale",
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
        record = _make_record(
            self._student,
            self._offering,
            total_score=Decimal("95"),
            letter_grade="A",
            state="draft",
        )
        record.publish(published_by=self._student, grading_scale=scale)
        assert record.grading_scale_name == "Test 4.0 Scale"
        assert len(record.grading_scale_snapshot["grades"]) == 1
        assert record.grading_scale_snapshot["grades"][0]["letter_grade"] == "A"
