"""
T-AN-01 acceptance tests — advanced analytics.

- Scatter: one point per student (grade % vs completion %).
- Submission summary: per-assessment counts.
- Institution roll-up: admin-only.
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
    GradeRecord,
    Institution,
    ScoreEntry,
    Term,
)
from academic.models.content_delivery import ContentProgress
from academic.services.course_analytics_service import (
    institution_rollup,
    offering_scatter,
    offering_submission_summary,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def base(db):
    inst = Institution.objects.create(name="TI", short_name="TI")
    dept = Department.objects.create(name="AVN", code="AVN", institution=inst)
    session = AcademicSession.objects.create(
        institution=inst,
        name="AY",
        code="AY26",
        start_date="2026-09-01",
        end_date="2027-06-15",
    )
    now = timezone.now().date()
    term = Term.objects.create(
        session=session,
        name="F26",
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
        title="Aviation",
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
    mod = CourseModule.objects.create(course=course, title="M", order=1)
    item = ContentItem.objects.create(
        module=mod,
        title="C",
        content_type="rich_text",
        order=1,
    )
    comp = AssessmentComponent.objects.create(
        course_offering=offering,
        name="Exam",
        max_score=Decimal("100"),
        weight=Decimal("100"),
        order=1,
    )
    return {"institution": inst, "course": course, "offering": offering, "item": item, "comp": comp}


@pytest.fixture
def student(base, db):
    from django.contrib.auth import get_user_model

    User = get_user_model()
    s = User.objects.create(
        email="student@test.com",
        first_name="A",
        last_name="S",
        role="student",
        is_active=True,
    )
    e = Enrollment.objects.create(
        student=s,
        course_offering=base["offering"],
        status="active",
        enrollment_source="test",
    )
    ContentProgress.objects.create(
        enrollment=e, content_item=base["item"], completed_at=timezone.now()
    )
    ScoreEntry.objects.create(
        student=s, component=base["comp"], earned_score=Decimal("85"), status="graded"
    )
    GradeRecord.objects.create(
        student=s,
        course_offering=base["offering"],
        total_score=Decimal("85.00"),
        letter_grade="B+",
        state="published",
    )
    return s


class TestAdvancedAnalytics:
    def test_scatter_has_point(self, base, student):
        result = offering_scatter(base["offering"])
        assert len(result["points"]) == 1
        p = result["points"][0]
        assert p["student_id"] == student.id
        assert p["completion"] == 1.0
        assert p["grade_pct"] == 85.0

    def test_submission_summary(self, base, student):
        result = offering_submission_summary(base["offering"])
        assert len(result["components"]) == 1
        c = result["components"][0]
        assert c["graded"] == 1

    def test_institution_rollup(self, base, student):
        result = institution_rollup(base["institution"])
        assert len(result["offerings"]) == 1
        row = result["offerings"][0]
        assert row["total_students"] == 1
        assert row["completed_students"] == 1
        assert row["avg_grade"] == 85.0
