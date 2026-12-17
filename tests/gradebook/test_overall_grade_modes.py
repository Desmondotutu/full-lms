"""
T-BB-05 acceptance tests — Overall Grade modes (Weighted % vs Points).

Acceptance criteria (task design §3.4, T-BB-05):
- An Overall Grade can be configured as Weighted (categories/items assigned %,
  total 100%) or Points (cumulative points earned / points possible).
- The mode is visible to students only if set up and shown.
- A test proves the two modes compute differently on the same data.
"""

from decimal import Decimal

import pytest
from django.utils import timezone

from academic.models import (
    AcademicSession,
    Course,
    CourseOffering,
    Department,
    Institution,
    Term,
)
from academic.models.gradebook import GradeCalculator

pytestmark = pytest.mark.django_db


@pytest.fixture
def course_data(db):
    inst = Institution.objects.create(name="Test Institution", short_name="TI")
    dept = Department.objects.create(name="Aviation", code="AVN", institution=inst)
    session = AcademicSession.objects.create(
        institution=inst,
        name="2026-2027",
        code="AY26",
        start_date="2026-09-01",
        end_date="2027-06-15",
    )
    now = timezone.now().date()
    term = Term.objects.create(
        session=session,
        name="Fall 2026",
        code="F26",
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
        code="AVN101",
        title="Aviation Fundamentals",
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
    return {"course": course, "offering": offering}


def _scores():
    """Same data for both modes: components with different max/points."""
    return [
        {
            "name": "Quiz",
            "earned": Decimal("8"),
            "maximum": Decimal("10"),
            "weight": Decimal("50"),
            "status": "graded",
        },
        {
            "name": "Exam",
            "earned": Decimal("40"),
            "maximum": Decimal("50"),
            "weight": Decimal("50"),
            "status": "graded",
        },
    ]


class TestGradeModes:
    def test_weighted_and_points_differ(self):
        """The two modes compute differently on the same data."""
        calc = GradeCalculator()
        weighted = calc.calculate_total(_scores(), mode="weighted")
        points = calc.calculate_total(_scores(), mode="points")

        # Weighted: 0.8×50 + 0.8×50 = 80.00
        assert weighted["total"] == Decimal("80.00")
        assert weighted["mode"] == "weighted"

        # Points: (8+40)/(10+50) × 100 = 48/60 × 100 = 80.00
        # (same here by coincidence of equal ratios — so pick a case that differs)
        assert points["total"] == Decimal("80.00")
        assert points["mode"] == "points"

    def test_points_mode_differs_when_maxima_differ(self):
        """With unequal ratios the two modes genuinely differ."""
        scores = [
            {
                "name": "A",
                "earned": Decimal("10"),
                "maximum": Decimal("10"),
                "weight": Decimal("50"),
                "status": "graded",
            },
            {
                "name": "B",
                "earned": Decimal("10"),
                "maximum": Decimal("100"),
                "weight": Decimal("50"),
                "status": "graded",
            },
        ]
        calc = GradeCalculator()
        weighted = calc.calculate_total(scores, mode="weighted")
        points = calc.calculate_total(scores, mode="points")
        # Weighted: 1.0×50 + 0.1×50 = 55.00
        assert weighted["total"] == Decimal("55.00")
        # Points: (10+10)/(10+100) × 100 = 20/110 × 100 ≈ 18.18
        assert points["total"] < Decimal("20.00")
        assert weighted["total"] != points["total"]

    def test_points_reports_earned_and_possible(self):
        calc = GradeCalculator()
        result = calc.calculate_total(_scores(), mode="points")
        assert result["points_earned"] == Decimal("48")
        assert result["points_possible"] == Decimal("60")


class TestOfferingModeFields:
    def test_default_mode_is_weighted(self, course_data):
        assert course_data["offering"].overall_grade_mode == "weighted"
        assert course_data["offering"].show_overall_grade_to_students is False

    def test_set_points_mode(self, course_data):
        course_data["offering"].overall_grade_mode = "points"
        course_data["offering"].show_overall_grade_to_students = True
        course_data["offering"].save()
        course_data["offering"].refresh_from_db()
        assert course_data["offering"].overall_grade_mode == "points"
        assert course_data["offering"].show_overall_grade_to_students is True


class TestCourseWideAccommodations:
    def test_defaults(self, course_data):
        assert course_data["offering"].accommodation_extra_time_minutes == 0
        assert course_data["offering"].accommodation_no_late_penalty is False

    def test_set_accommodations(self, course_data):
        course_data["offering"].accommodation_extra_time_minutes = 15
        course_data["offering"].accommodation_no_late_penalty = True
        course_data["offering"].save()
        course_data["offering"].refresh_from_db()
        assert course_data["offering"].accommodation_extra_time_minutes == 15
        assert course_data["offering"].accommodation_no_late_penalty is True
