"""
T-BB-01 acceptance tests — Batch Edit (bulk dates/visibility/delete + shift).

Acceptance criteria (task design §3.4, T-BB-01):
- An instructor can select multiple content items and edit dates, change
  visibility, or delete them in one action.
- Dates can be shifted by course start date or by N days.
- The action is audited.
- Bulk delete requires confirmation.
"""

from datetime import timedelta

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

pytestmark = pytest.mark.django_db


@pytest.fixture
def tenant_data(db):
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
    return {"institution": inst, "dept": dept, "term": term, "course": course, "offering": offering}


@pytest.fixture
def instructor(tenant_data, db):
    from django.contrib.auth import get_user_model

    User = get_user_model()
    inst = User.objects.create(
        email="instructor@test.com",
        first_name="Prof",
        last_name="Teacher",
        role="instructor",
        is_active=True,
    )
    # Assign as the offering's primary instructor so course-level edit rights
    # are resolved (COURSE_EDIT via the instructor course role).
    tenant_data["offering"].instructor = inst
    tenant_data["offering"].save()
    return inst


@pytest.fixture
def items(tenant_data, db):
    mod = CourseModule.objects.create(
        course=tenant_data["course"],
        title="Module 1",
        order=1,
        is_published=True,
    )
    i1 = ContentItem.objects.create(
        module=mod,
        title="Item 1",
        content_type="rich_text",
        order=1,
        is_published=True,
        body="<p>1</p>",
    )
    i2 = ContentItem.objects.create(
        module=mod,
        title="Item 2",
        content_type="rich_text",
        order=2,
        is_published=False,
        body="<p>2</p>",
    )
    i3 = ContentItem.objects.create(
        module=mod,
        title="Item 3",
        content_type="rich_text",
        order=3,
        is_published=True,
        body="<p>3</p>",
    )
    return {"module": mod, "i1": i1, "i2": i2, "i3": i3}


def _client(user):
    c = APIClient()
    c.force_authenticate(user=user)
    return c


class TestBatchEditVisibility:
    def test_publish_multiple_items(self, tenant_data, instructor, items):
        c = _client(instructor)
        resp = c.post(
            "/api/batch-edit/",
            {
                "course_id": tenant_data["course"].id,
                "item_ids": [items["i1"].id, items["i2"].id],
                "action": "update",
                "changes": {"is_published": True},
            },
            format="json",
        )
        assert resp.status_code == 200, resp.content
        items["i1"].refresh_from_db()
        items["i2"].refresh_from_db()
        assert items["i1"].is_published is True
        assert items["i2"].is_published is True


class TestBatchEditDates:
    def test_set_release_date(self, tenant_data, instructor, items):
        c = _client(instructor)
        release = "2026-11-20T09:00:00Z"
        resp = c.post(
            "/api/batch-edit/",
            {
                "course_id": tenant_data["course"].id,
                "item_ids": [items["i1"].id, items["i3"].id],
                "action": "update",
                "changes": {"release_at": release},
            },
            format="json",
        )
        assert resp.status_code == 200, resp.content
        items["i1"].refresh_from_db()
        items["i3"].refresh_from_db()
        assert items["i1"].release_at is not None
        assert items["i3"].release_at is not None

    def test_shift_dates_by_days(self, tenant_data, instructor, items):
        base = timezone.now() - timedelta(days=10)
        items["i1"].release_at = base
        items["i1"].save()
        c = _client(instructor)
        resp = c.post(
            "/api/batch-edit/",
            {
                "course_id": tenant_data["course"].id,
                "item_ids": [items["i1"].id],
                "action": "update",
                "changes": {},
                "shift_days": 7,
            },
            format="json",
        )
        assert resp.status_code == 200, resp.content
        items["i1"].refresh_from_db()
        assert items["i1"].release_at == base + timedelta(days=7)


class TestBatchDelete:
    def test_delete_requires_confirmation(self, tenant_data, instructor, items):
        c = _client(instructor)
        resp = c.post(
            "/api/batch-edit/",
            {
                "course_id": tenant_data["course"].id,
                "item_ids": [items["i1"].id],
                "action": "delete",
            },
            format="json",
        )
        assert resp.status_code == 400
        assert ContentItem.objects.filter(pk=items["i1"].id).exists()

    def test_delete_with_confirmation(self, tenant_data, instructor, items):
        c = _client(instructor)
        resp = c.post(
            "/api/batch-edit/",
            {
                "course_id": tenant_data["course"].id,
                "item_ids": [items["i1"].id, items["i2"].id],
                "action": "delete",
                "confirm_delete": True,
            },
            format="json",
        )
        assert resp.status_code == 200, resp.content
        assert not ContentItem.objects.filter(pk__in=[items["i1"].id, items["i2"].id]).exists()
        assert ContentItem.objects.filter(pk=items["i3"].id).exists()


class TestBatchEditValidation:
    def test_unknown_item_rejected(self, tenant_data, instructor, items):
        c = _client(instructor)
        resp = c.post(
            "/api/batch-edit/",
            {
                "course_id": tenant_data["course"].id,
                "item_ids": [999999],
                "action": "update",
                "changes": {},
            },
            format="json",
        )
        assert resp.status_code == 400

    def test_cross_course_rejected(self, tenant_data, instructor, items, db):
        inst2 = Institution.objects.create(name="Other", short_name="OT")
        dept2 = Department.objects.create(name="Other", code="OTH", institution=inst2)
        other = Course.objects.create(
            institution=inst2,
            department=dept2,
            code="OTH101",
            title="Other",
            credits=2,
            level="undergraduate",
        )
        mod2 = CourseModule.objects.create(
            course=other,
            title="M",
            order=1,
            is_published=True,
        )
        other_item = ContentItem.objects.create(
            module=mod2,
            title="Other item",
            content_type="rich_text",
            order=1,
            is_published=True,
        )
        c = _client(instructor)
        resp = c.post(
            "/api/batch-edit/",
            {
                "course_id": tenant_data["course"].id,
                "item_ids": [items["i1"].id, other_item.id],
                "action": "update",
                "changes": {},
            },
            format="json",
        )
        assert resp.status_code == 400

    def test_invalid_datetime_rejected(self, tenant_data, instructor, items):
        c = _client(instructor)
        resp = c.post(
            "/api/batch-edit/",
            {
                "course_id": tenant_data["course"].id,
                "item_ids": [items["i1"].id],
                "action": "update",
                "changes": {"release_at": "not-a-date"},
            },
            format="json",
        )
        assert resp.status_code == 400

    def test_student_cannot_batch_edit(self, tenant_data, items, db):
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
            course_offering=tenant_data["offering"],
            status="active",
            enrollment_source="test",
        )
        c = _client(student)
        resp = c.post(
            "/api/batch-edit/",
            {
                "course_id": tenant_data["course"].id,
                "item_ids": [items["i1"].id],
                "action": "update",
                "changes": {"is_published": True},
            },
            format="json",
        )
        # student holds no COURSE_EDIT/CONTENT_BUILD course permission → 403
        assert resp.status_code in (403, 400)
