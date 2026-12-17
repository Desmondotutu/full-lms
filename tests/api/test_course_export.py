"""
T-BB-12 acceptance tests — course export / archive.

Acceptance criteria (task design §3.4, T-BB-12):
- A content-only export exists (modules, content, components).
- An archive package (content + data) can be exported.
"""

from decimal import Decimal

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from academic.models import (
    AcademicSession,
    AssessmentComponent,
    ContentItem,
    Course,
    CourseModule,
    CourseOffering,
    Department,
    Institution,
    Term,
)
from academic.services.course_export_service import export_course, export_course_zip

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
    return {"course": course, "offering": offering, "item": item, "comp": comp, "module": mod}


class TestContentExport:
    def test_content_export_lists_modules_and_items(self, course_data):
        doc = export_course(course_data["course"], scope="content")
        assert doc["course"]["code"] == "AVN101"
        assert len(doc["modules"]) == 1
        assert doc["modules"][0]["title"] == "Module 1"
        assert len(doc["modules"][0]["content_items"]) == 1
        assert len(doc["assessment_components"]) == 1
        assert "data" not in doc  # content-only

    def test_archive_export_includes_data(self, course_data):
        doc = export_course(course_data["course"], scope="archive")
        assert "data" in doc
        assert "enrollments" in doc["data"]
        assert "score_entries" in doc["data"]

    def test_zip_export_returns_bytes(self, course_data):
        payload = export_course_zip(course_data["course"], scope="archive")
        # ZIP starts with the local file header magic "PK"
        assert payload[:2] == b"PK"
        assert len(payload) > 0

    def test_invalid_scope_rejected(self, course_data):
        import pytest as _pytest

        with _pytest.raises(ValueError):
            export_course(course_data["course"], scope="bogus")


class TestExportEndpoint:
    def test_content_export_endpoint(self, course_data, db):
        from django.contrib.auth import get_user_model

        User = get_user_model()
        admin = User.objects.create(
            email="admin@test.com",
            first_name="A",
            last_name="D",
            role="institution_admin",
            is_active=True,
        )
        # Export is a course-content read: the caller needs standing in the
        # course. An institution_admin is deliberately not a member of every
        # course (tests/security/test_course_access.py:566), so this user is
        # made the offering's instructor — the same membership the batch-edit
        # fixture uses.
        course_data["offering"].instructor = admin
        course_data["offering"].save()
        c = APIClient()
        c.force_authenticate(user=admin)
        resp = c.get(f"/api/courses/{course_data['course'].id}/export/?scope=content")
        assert resp.status_code == 200, resp.content
        assert resp.data["course"]["code"] == "AVN101"

    def test_archive_zip_endpoint(self, course_data, db):
        from django.contrib.auth import get_user_model

        User = get_user_model()
        admin = User.objects.create(
            email="admin2@test.com",
            first_name="B",
            last_name="D",
            role="institution_admin",
            is_active=True,
        )
        course_data["offering"].instructor = admin
        course_data["offering"].save()
        c = APIClient()
        c.force_authenticate(user=admin)
        resp = c.get(f"/api/courses/{course_data['course'].id}/export/?scope=archive&as=zip")
        assert resp.status_code == 200
        assert resp["Content-Type"].startswith("application/zip")
        assert resp.content[:2] == b"PK"
