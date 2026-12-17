"""
Tests for the Blackboard-style student preview user (row #41 parity).

Entering student preview now creates a preview student whose username is the
instructor's username with `_previewuser` appended and whose last name gets
`_PreviewUser`, enrolls it active in the course, and impersonates it for
learner endpoints. Exiting offers save-or-delete.
"""

import uuid
from datetime import date

import pytest
from rest_framework.test import APIClient

from academic.models import ContentProgress, Enrollment
from accounts.models.custom_user import CustomUser

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "TestPass123!"

BASE = "/api/progress-reports/student-preview"


def _user(prefix, role):
    suffix = uuid.uuid4().hex[:8]
    return CustomUser.objects.create_user(
        email=f"{prefix}_{suffix}@aviatolms.com",
        password=TEST_PASSWORD,
        first_name=prefix.title(),
        last_name="Tester",
        role=role,
        is_active=True,
    )


def _client(user):
    c = APIClient(SERVER_NAME=TEST_DOMAIN)
    c.force_authenticate(user)
    return c


@pytest.fixture
def setup(db):
    from academic.models import Course, CourseOffering
    from academic.models.institution import AcademicSession, Institution, Term

    suffix = uuid.uuid4().hex[:6]
    inst = Institution.objects.create(
        name=f"PVU Inst {suffix}",
        short_name=f"PVU{suffix}",
    )
    session = AcademicSession.objects.create(
        institution=inst,
        name="2026",
        start_date=date(2026, 1, 1),
        end_date=date(2027, 12, 31),
        is_current=True,
    )
    term = Term.objects.create(
        session=session,
        name="Spring 2027",
        code=f"SP{suffix}",
        start_date=date(2027, 1, 10),
        end_date=date(2027, 5, 20),
        registration_open=date(2026, 12, 1),
        registration_close=date(2027, 1, 31),
        add_deadline=date(2027, 1, 31),
        drop_deadline=date(2027, 2, 10),
        grade_submission_deadline=date(2027, 5, 20),
    )
    instructor = _user("pvuinstr", "instructor")
    course = Course.objects.create(
        code=f"PVU{suffix}",
        title="Preview User 101",
        institution=inst,
        credits=3,
    )
    offering = CourseOffering.objects.create(
        course=course,
        term=term,
        section="01",
        instructor=instructor,
        status="open",
        capacity=30,
    )
    return {
        "inst": inst,
        "term": term,
        "course": course,
        "offering": offering,
        "instructor": instructor,
    }


def _module_with_items(course, *, published=True, item_published=True):
    from academic.models import ContentItem, CourseModule

    mod = CourseModule.objects.create(
        course=course,
        title="Module 1",
        order=1,
        is_published=published,
    )
    item = ContentItem.objects.create(
        module=mod,
        title="Lesson 1",
        content_type="rich_text",
        order=1,
        is_published=item_published,
    )
    return mod, item


class TestStudentPreviewUser:
    def test_enter_creates_preview_user_with_blackboard_naming(self, setup):
        c = _client(setup["instructor"])
        r = c.post(f"{BASE}/enter/", {"course_id": setup["course"].id}, format="json")
        assert r.status_code == 200, r.data
        pu = r.data["preview_user"]
        local = setup["instructor"].email.split("@")[0]
        domain = setup["instructor"].email.split("@")[1]
        assert pu["email"] == f"{local}_previewuser@{domain}"
        assert pu["last_name"] == "Pvuinstr_PreviewUser" or pu["last_name"].endswith("_PreviewUser")
        assert pu["role"] == "student"
        assert r.data["enrollment_id"] is not None

        # The preview student is enrolled active in the course.
        enrollments = Enrollment.objects.filter(
            student__email=pu["email"],
            course_offering=setup["offering"],
            status="active",
        )
        assert enrollments.exists()

    def test_enter_reuses_same_preview_user(self, setup):
        c = _client(setup["instructor"])
        r1 = c.post(f"{BASE}/enter/", {"course_id": setup["course"].id}, format="json")
        c.post(f"{BASE}/exit/", {"delete_data": False}, format="json")
        r2 = c.post(f"{BASE}/enter/", {"course_id": setup["course"].id}, format="json")
        assert r1.data["preview_user"]["id"] == r2.data["preview_user"]["id"]

    def test_non_staff_forbidden(self, setup):
        outsider = _user("pvuoutsider", "student")
        c = _client(outsider)
        r = c.post(f"{BASE}/enter/", {"course_id": setup["course"].id}, format="json")
        assert r.status_code == 403, r.data

    def test_state_includes_preview_user(self, setup):
        c = _client(setup["instructor"])
        c.post(f"{BASE}/enter/", {"course_id": setup["course"].id}, format="json")
        r = c.get(f"{BASE}/state/")
        assert r.status_code == 200
        assert r.data["active"] is True
        assert r.data["preview_user"] is not None
        assert r.data["preview_user"]["email"].endswith("_previewuser@aviatolms.com")

    def test_progress_records_as_preview_user(self, setup):
        mod, item = _module_with_items(setup["course"])
        c = _client(setup["instructor"])
        c.post(f"{BASE}/enter/", {"course_id": setup["course"].id}, format="json")
        r = c.post(f"/api/content-progress/{item.id}/mark-started/", format="json")
        assert r.status_code == 200, r.data

        # The progress row belongs to the preview user's enrollment.
        progress = ContentProgress.objects.filter(content_item=item)
        assert progress.exists()
        enrollment = progress.first().enrollment
        assert enrollment.student.email.endswith("_previewuser@aviatolms.com")
        assert enrollment.course_offering == setup["offering"]

    def test_exit_delete_removes_user_and_data(self, setup):
        mod, item = _module_with_items(setup["course"])
        c = _client(setup["instructor"])
        c.post(f"{BASE}/enter/", {"course_id": setup["course"].id}, format="json")
        c.post(f"/api/content-progress/{item.id}/mark-started/", format="json")

        r = c.post(f"{BASE}/exit/", {"delete_data": True}, format="json")
        assert r.status_code == 200, r.data
        assert r.data["deleted"] is True
        assert r.data["active"] is False

        # Preview user, enrollment and progress are gone.
        local = setup["instructor"].email.split("@")[0]
        assert not CustomUser.objects.filter(email=f"{local}_previewuser@aviatolms.com").exists()
        assert not Enrollment.objects.filter(
            course_offering=setup["offering"], enrollment_source="student_preview"
        ).exists()
        assert not ContentProgress.objects.filter(content_item=item).exists()

    def test_exit_save_keeps_preview_user(self, setup):
        c = _client(setup["instructor"])
        c.post(f"{BASE}/enter/", {"course_id": setup["course"].id}, format="json")
        r = c.post(f"{BASE}/exit/", {"delete_data": False}, format="json")
        assert r.status_code == 200, r.data
        assert r.data["deleted"] is False
        local = setup["instructor"].email.split("@")[0]
        assert CustomUser.objects.filter(email=f"{local}_previewuser@aviatolms.com").exists()

    def test_learner_view_uses_preview_progress(self, setup):
        mod, item = _module_with_items(setup["course"])
        c = _client(setup["instructor"])
        c.post(f"{BASE}/enter/", {"course_id": setup["course"].id}, format="json")
        c.post(f"/api/content-progress/{item.id}/mark-completed/", format="json")
        # Use the action-style endpoint used by the modal.
        r = c.get("/api/progress-reports/student-preview/", {"course_id": setup["course"].id})
        assert r.status_code == 200, r.data
        items = [i for m in r.data["modules"] for i in m["content_items"]]
        target = next(i for i in items if i["id"] == item.id)
        assert target["progress_status"] == "completed"
