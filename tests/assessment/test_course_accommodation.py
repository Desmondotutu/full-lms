"""
T-BB-07 — course-wide accommodation extends the assessment deadline.

The course-wide extra-time setting (CourseOffering.accommodation_extra_time_minutes)
is applied on top of per-assessment accommodations when an attempt starts.
"""

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from academic.models import (
    AcademicSession,
    ContentItem,
    Course,
    CourseModule,
    CourseOffering,
    Department,
    Enrollment,
    Institution,
    Term,
)
from assessment.models import Assessment, AssessmentAttempt
from assessment.models.assessment_config import AssessmentSection

pytestmark = pytest.mark.django_db


@pytest.fixture
def base(db):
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
    mod = CourseModule.objects.create(course=course, title="M", order=1)
    ContentItem.objects.create(module=mod, title="C", content_type="rich_text", order=1)
    return {"course": course, "offering": offering, "term": term}


@pytest.fixture
def student(base):
    from django.contrib.auth import get_user_model

    User = get_user_model()
    s = User.objects.create(
        email="student@test.com",
        first_name="A",
        last_name="S",
        role="student",
        is_active=True,
    )
    Enrollment.objects.create(
        student=s,
        course_offering=base["offering"],
        status="active",
        enrollment_source="test",
    )
    return s


@pytest.fixture
def assessment(base):
    a = Assessment.objects.create(
        course_offering=base["offering"],
        title="Timed exam",
        time_limit_minutes=30,
        status="published",
    )
    AssessmentSection.objects.create(assessment=a, title="S", order=1)
    return a


def _client(user):
    return APIClient()


class TestCourseWideAccommodation:
    def test_deadline_includes_course_wide_extra_time(self, base, student, assessment):
        base["offering"].accommodation_extra_time_minutes = 15
        base["offering"].save()

        c = APIClient()
        c.force_authenticate(user=student)
        resp = c.post(
            "/api/attempts/start/",
            {"assessment_id": assessment.id},
            format="json",
        )
        assert resp.status_code in (200, 201), resp.content
        attempt = AssessmentAttempt.objects.filter(assessment=assessment, student=student).first()
        assert attempt is not None
        expected = timezone.now() + timezone.timedelta(minutes=45)  # 30 + 15
        delta = (attempt.deadline_at - expected).total_seconds()
        assert abs(delta) < 60, f"deadline {attempt.deadline_at} vs expected {expected}"

    def test_no_course_wide_accommodation(self, base, student, assessment):
        c = APIClient()
        c.force_authenticate(user=student)
        resp = c.post(
            "/api/attempts/start/",
            {"assessment_id": assessment.id},
            format="json",
        )
        assert resp.status_code in (200, 201), resp.content
        attempt = AssessmentAttempt.objects.filter(assessment=assessment, student=student).first()
        assert attempt is not None
        expected = timezone.now() + timezone.timedelta(minutes=30)
        delta = (attempt.deadline_at - expected).total_seconds()
        assert abs(delta) < 60
