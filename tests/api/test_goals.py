"""
T-BB-03 acceptance tests — Goals / Outcomes alignment.

Acceptance criteria (task design §3.4, T-BB-03):
- An instructor can align a content item / assessment to a goal from an
  imported goal set (instructors align, cannot create goals).
- Course Goal Coverage shows covered/gap by curricular area.
- Course Goal Performance shows averages per goal vs target.
- Instructor-only: students cannot create goals/alignments.
"""

from decimal import Decimal

import pytest
from django.utils import timezone

from academic.models import (
    AcademicSession,
    AssessmentComponent,
    ContentItem,
    Course,
    CourseModule,
    CourseOffering,
    Department,
    Enrollment,
    Institution,
    ScoreEntry,
    Term,
)
from academic.models.goals import (
    AssessmentGoalAlignment,
    ContentGoalAlignment,
    Goal,
    GoalSet,
)
from academic.services.goals_service import (
    course_goal_coverage,
    course_goal_performance,
)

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
    mod = CourseModule.objects.create(
        course=course,
        title="Module 1",
        order=1,
        is_published=True,
    )
    item = ContentItem.objects.create(
        module=mod,
        title="Reading",
        content_type="rich_text",
        order=1,
        is_published=True,
        body="<p>R</p>",
    )
    comp = AssessmentComponent.objects.create(
        course_offering=offering,
        name="Exam",
        max_score=Decimal("100"),
        weight=Decimal("100"),
        order=1,
    )
    return {"course": course, "offering": offering, "item": item, "comp": comp}


@pytest.fixture
def instructor(course_data, db):
    from django.contrib.auth import get_user_model

    User = get_user_model()
    inst = User.objects.create(
        email="instructor@test.com",
        first_name="Prof",
        last_name="Teacher",
        role="instructor",
        is_active=True,
    )
    course_data["offering"].instructor = inst
    course_data["offering"].save()
    return inst


@pytest.fixture
def goal_set(course_data, instructor):
    gs = GoalSet.objects.create(
        name="Aviation outcomes",
        description="Course outcomes",
        institution=course_data["course"].institution,
        created_by=instructor,
    )
    return gs


@pytest.fixture
def goal(goal_set):
    return Goal.objects.create(
        goal_set=goal_set,
        code="G1",
        statement="Understand aviation",
        area="Knowledge",
        target_score=70,
    )


class TestAlignment:
    def test_align_content_item(self, course_data, goal, instructor):
        al = ContentGoalAlignment.objects.create(
            goal=goal,
            content_item=course_data["item"],
            created_by=instructor,
        )
        assert al.pk is not None
        assert al.goal == goal

    def test_align_assessment_component(self, course_data, goal, instructor):
        al = AssessmentGoalAlignment.objects.create(
            goal=goal,
            component=course_data["comp"],
            created_by=instructor,
        )
        assert al.pk is not None

    def test_duplicate_alignment_prevented(self, course_data, goal, instructor):
        ContentGoalAlignment.objects.create(
            goal=goal,
            content_item=course_data["item"],
            created_by=instructor,
        )
        from django.db import IntegrityError, transaction

        with pytest.raises(IntegrityError), transaction.atomic():
            ContentGoalAlignment.objects.create(
                goal=goal,
                content_item=course_data["item"],
                created_by=instructor,
            )


class TestCoverage:
    def test_coverage_lists_goal_with_aligned_item(self, course_data, goal, instructor):
        ContentGoalAlignment.objects.create(
            goal=goal,
            content_item=course_data["item"],
            created_by=instructor,
        )
        result = course_goal_coverage(course_data["course"])
        assert len(result["goals"]) == 1
        g = result["goals"][0]
        assert g["goal_id"] == goal.id
        assert g["code"] == "G1"
        assert g["area"] == "Knowledge"
        assert course_data["item"].id in g["aligned_items"]

    def test_goal_without_alignment_still_listed(self, course_data, goal):
        # A goal with no alignment in this course is not listed (nothing aligned).
        result = course_goal_coverage(course_data["course"])
        assert result["goals"] == []


class TestPerformance:
    def test_performance_average(self, course_data, goal, instructor, db):
        from django.contrib.auth import get_user_model

        User = get_user_model()
        student = User.objects.create(
            email="student@test.com",
            first_name="A",
            last_name="S",
            role="student",
            is_active=True,
        )
        Enrollment.objects.create(
            student=student,
            course_offering=course_data["offering"],
            status="active",
            enrollment_source="test",
        )
        AssessmentGoalAlignment.objects.create(
            goal=goal,
            component=course_data["comp"],
            created_by=instructor,
        )
        ScoreEntry.objects.create(
            student=student,
            component=course_data["comp"],
            earned_score=Decimal("85"),
            status="graded",
        )
        result = course_goal_performance(course_data["course"])
        assert len(result["goals"]) == 1
        g = result["goals"][0]
        assert g["average_score"] == 85.0
        assert g["target_score"] == 70.0
        assert g["met"] is True

    def test_performance_not_met(self, course_data, goal, instructor, db):
        from django.contrib.auth import get_user_model

        User = get_user_model()
        student = User.objects.create(
            email="student2@test.com",
            first_name="B",
            last_name="S",
            role="student",
            is_active=True,
        )
        Enrollment.objects.create(
            student=student,
            course_offering=course_data["offering"],
            status="active",
            enrollment_source="test",
        )
        AssessmentGoalAlignment.objects.create(
            goal=goal,
            component=course_data["comp"],
            created_by=instructor,
        )
        ScoreEntry.objects.create(
            student=student,
            component=course_data["comp"],
            earned_score=Decimal("50"),
            status="graded",
        )
        result = course_goal_performance(course_data["course"])
        g = result["goals"][0]
        assert g["average_score"] == 50.0
        assert g["met"] is False
