"""
T-CUT-01 acceptance tests — migration ETL import (D2).

- Import is additive and idempotent: re-importing creates no duplicates.
- Validation/reconciliation report is returned.
- Student ID is the cross-system key for enrollments.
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
from connectors.etl import MigrationImportService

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
    comp = AssessmentComponent.objects.create(
        course_offering=offering,
        name="Exam",
        max_score=Decimal("100"),
        weight=Decimal("100"),
        order=1,
    )
    return {"course": course, "offering": offering, "comp": comp}


def _payload(base, *, student_id="S1001", email="stu@test.com"):
    return {
        "courses": [{"code": "AVN101", "title": "Aviation Fundamentals", "credits": 3}],
        "offerings": [{"course_code": "AVN101", "section": "A1"}],
        "users": [
            {
                "email": email,
                "first_name": "A",
                "last_name": "S",
                "role": "student",
                "student_id": student_id,
            }
        ],
        "enrollments": [
            {
                "student_id": student_id,
                "email": email,
                "course_code": "AVN101",
                "section": "A1",
            }
        ],
        "scores": [
            {
                "student_id": student_id,
                "email": email,
                "course_code": "AVN101",
                "component_name": "Exam",
                "earned_score": "85",
                "status": "graded",
            }
        ],
        "grade_records": [
            {
                "student_id": student_id,
                "course_code": "AVN101",
                "section": "A1",
                "total_score": "85.00",
                "letter_grade": "B+",
            }
        ],
    }


class TestMigrationImport:
    def test_import_all(self, base):
        report = MigrationImportService().import_all(_payload(base))
        summary = report["summary"]
        assert summary["total_errors"] == 0
        # users + enrollments + scores + grade_records are newly imported
        # (course/offering already exist from the fixture → counted as duplicates).
        assert summary["total_imported"] >= 4
        assert Enrollment.objects.filter(student__staff_id="S1001").count() == 1
        assert ScoreEntry.objects.filter(component=base["comp"]).count() == 1

    def test_import_is_idempotent(self, base):
        service = MigrationImportService()
        service.import_all(_payload(base))
        second = service.import_all(_payload(base))
        # No duplicate enrollments/scores created.
        assert Enrollment.objects.filter(student__staff_id="S1001").count() == 1
        assert ScoreEntry.objects.filter(component=base["comp"]).count() == 1
        assert second["summary"]["total_duplicates"] >= 5

    def test_unknown_course_reported(self, base):
        payload = _payload(base)
        payload["enrollments"][0]["course_code"] = "NOPE"
        report = MigrationImportService().import_all(payload)
        assert report["summary"]["total_errors"] > 0
