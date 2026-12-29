"""P3 admin platform: branding (H6), quotas (H10), batch ops (H5),
TOE seed roles (D1)."""
import uuid
from datetime import date

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "TestPass123!"


def _user(prefix, role, **extra):
    suffix = uuid.uuid4().hex[:8]
    return CustomUser.objects.create_user(
        email=f"{prefix}_{suffix}@aviatolms.com",
        password=TEST_PASSWORD,
        first_name=prefix.title(),
        last_name="Tester",
        role=role,
        is_active=True,
        **extra,
    )


def _client(user):
    client = APIClient(SERVER_NAME=TEST_DOMAIN)
    client.force_authenticate(user)
    return client


@pytest.fixture(autouse=True)
def media_root(tmp_path, settings):
    settings.MEDIA_ROOT = str(tmp_path)
    return tmp_path


@pytest.fixture
def admin(db):
    return _user("p3admin", "institution_admin")


@pytest.fixture
def setup(db):
    from academic.models import (
        AcademicSession, Course, CourseOffering, Institution, Program, Term,
    )

    suffix = uuid.uuid4().hex[:6]
    inst = Institution.objects.create(
        name=f"P3 Inst {suffix}", short_name=f"P3{suffix}")
    session = AcademicSession.objects.create(
        institution=inst, name="2026", start_date=date(2026, 1, 1),
        end_date=date(2026, 12, 31), is_current=True,
    )
    term = Term.objects.create(
        session=session, name="Fall 2026", code=f"F{suffix}",
        start_date=date(2026, 9, 1), end_date=date(2026, 12, 20),
        registration_open=date(2026, 8, 1), registration_close=date(2026, 9, 15),
        add_deadline=date(2026, 9, 10), drop_deadline=date(2026, 9, 20),
        grade_submission_deadline=date(2026, 12, 20),
    )
    program = Program.objects.create(
        institution=inst, name="Maintenance", code=f"AMT{suffix}",
        program_type="professional", total_credits_required=30,
    )
    instructor = _user("p3instructor", "instructor")
    course = Course.objects.create(
        institution=inst, code=f"P3C{suffix}", title="P3 Course",
        program=program, credits=3,
    )
    offering = CourseOffering.objects.create(
        course=course, term=term, section="01",
        instructor=instructor, status="open",
    )
    return {
        "institution": inst, "term": term, "program": program,
        "course": course, "offering": offering, "instructor": instructor,
        "suffix": suffix,
    }


# ── 4. Branding ───────────────────────────────────────────────────────

class TestBranding:
    def test_admin_edits_branding_and_platform_info_serves_it(self, admin, db):
        client = _client(admin)
        logo = SimpleUploadedFile(
            "logo.png", b"\x89PNG\r\n\x1a\nfake", content_type="image/png")
        resp = client.patch("/api/admin/branding/", {
            "platform_name": "AATC Training Portal",
            "brand_color": "#003366",
            "login_heading": "Welcome back",
            "login_text": "Sign in with your staff account.",
            "logo": logo,
        }, format="multipart")
        assert resp.status_code == 200, resp.content
        assert resp.data["platform_name"] == "AATC Training Portal"
        assert resp.data["has_uploaded_logo"] is True
        assert "branding/logo" in resp.data["logo_url"]
        # Regression (29 Dec 2026): the logo URL must be same-origin
        # relative like avatar URLs, never pinned to the API origin via
        # build_absolute_uri — the SPA origin could not load it while
        # profile pictures displayed fine. Cache-bust query included.
        assert resp.data["logo_url"].startswith("/media/branding/logo")
        assert "?v=" in resp.data["logo_url"]

        public = APIClient(SERVER_NAME=TEST_DOMAIN).get("/api/platform-info/")
        assert public.status_code == 200
        assert public.data["organization_name"] == "AATC Training Portal"
        assert public.data["brand_color"] == "#003366"
        assert public.data["login_heading"] == "Welcome back"
        assert public.data["login_text"] == "Sign in with your staff account."
        assert "branding/logo" in public.data["logo_url"]
        assert public.data["logo_url"].startswith("/media/branding/logo")

    def test_blank_fields_fall_back_to_env(self, admin, db, settings):
        settings.PLATFORM_NAME = "Env Platform"
        settings.BRAND_COLOR = "#112233"
        client = _client(admin)
        resp = client.patch("/api/admin/branding/", {
            "platform_name": "", "brand_color": "",
        }, format="json")
        assert resp.status_code == 200, resp.content
        assert resp.data["platform_name"] == "Env Platform"
        assert resp.data["brand_color"] == "#112233"

    def test_invalid_colour_and_non_admin_rejected(self, admin, db):
        resp = _client(admin).patch(
            "/api/admin/branding/", {"brand_color": "blue"}, format="json")
        assert resp.status_code == 400
        student = _user("p3student", "student")
        assert _client(student).get("/api/admin/branding/").status_code == 403
        assert _client(student).patch(
            "/api/admin/branding/", {"platform_name": "X"},
            format="json").status_code == 403

    def test_branding_is_singleton(self, admin, db):
        from core_platform.models import PlatformBranding

        client = _client(admin)
        client.patch("/api/admin/branding/",
                     {"platform_name": "One"}, format="json")
        client.patch("/api/admin/branding/",
                     {"platform_name": "Two"}, format="json")
        assert PlatformBranding.objects.count() == 1
        assert PlatformBranding.load().platform_name == "Two"


# ── 5. Quotas ─────────────────────────────────────────────────────────

class TestQuotas:
    def test_defaults_and_admin_update_including_2560(self, admin, db):
        client = _client(admin)
        resp = client.get("/api/admin/quotas/")
        assert resp.status_code == 200
        assert resp.data["max_upload_file_size_mb"] == 256
        assert resp.data["per_course_storage_quota_mb"] == 0

        resp = client.patch("/api/admin/quotas/", {
            "max_upload_file_size_mb": 2560,
            "per_course_storage_quota_mb": 5120,
        }, format="json")
        assert resp.status_code == 200, resp.content
        assert resp.data["max_upload_file_size_mb"] == 2560
        assert client.get("/api/admin/quotas/").data[
            "per_course_storage_quota_mb"] == 5120

        bad = client.patch("/api/admin/quotas/",
                           {"max_upload_file_size_mb": 0}, format="json")
        assert bad.status_code == 400
        student = _user("p3qstudent", "student")
        assert _client(student).get("/api/admin/quotas/").status_code == 403

    def _folder(self, setup):
        from academic.models import CourseFolder

        return CourseFolder.objects.create(
            course=setup["course"], title="Files")

    def test_oversize_upload_rejected(self, admin, setup):
        from core_platform.quotas import set_quota_settings

        set_quota_settings(max_upload_file_size_mb=1)
        folder = self._folder(setup)
        instructor = _client(setup["instructor"])
        big = SimpleUploadedFile(
            "big.pdf", b"x" * (1024 * 1024 + 1),
            content_type="application/pdf")
        resp = instructor.post(
            "/api/folder-files/", {"folder": folder.id, "file": big},
            format="multipart")
        assert resp.status_code == 400, resp.content
        assert "too large" in str(resp.data).lower()
        assert "1 MB" in str(resp.data)

    def test_course_quota_exceeded_rejected_and_usage_displayed(
            self, admin, setup):
        from core_platform.quotas import set_quota_settings

        set_quota_settings(max_upload_file_size_mb=256,
                           per_course_storage_quota_mb=1)
        folder = self._folder(setup)
        instructor = _client(setup["instructor"])
        first = SimpleUploadedFile(
            "a.pdf", b"x" * (600 * 1024), content_type="application/pdf")
        resp = instructor.post(
            "/api/folder-files/", {"folder": folder.id, "file": first},
            format="multipart")
        assert resp.status_code == 201, resp.content

        second = SimpleUploadedFile(
            "b.pdf", b"x" * (600 * 1024), content_type="application/pdf")
        resp = instructor.post(
            "/api/folder-files/", {"folder": folder.id, "file": second},
            format="multipart")
        assert resp.status_code == 400, resp.content
        assert "quota exceeded" in str(resp.data).lower()

        usage = _client(admin).get(
            f"/api/admin/quotas/courses/?search={setup['course'].code}")
        assert usage.status_code == 200
        rows = [c for c in usage.data["courses"]
                if c["id"] == setup["course"].id]
        assert len(rows) == 1
        assert rows[0]["used_bytes"] == 600 * 1024
        assert rows[0]["quota_mb"] == 1
        assert rows[0]["over_quota"] is False


# ── 6. Batch operations ───────────────────────────────────────────────

class TestBatchCourses:
    def _csv(self, setup, extra_rows=""):
        text = (
            "code,title,programme,term,credits,level\n"
            f"DGR{suffix(setup)},Dangerous Goods,{setup['program'].code},"
            f"{setup['term'].code},3,professional\n"
            f"BAD{suffix(setup)},Bad Level,,{setup['term'].code},"
            "notanumber,professional\n"
            ",Missing Code,,,,\n"
            + extra_rows
        )
        return SimpleUploadedFile(
            "courses.csv", text.encode(), content_type="text/csv")

    def test_batch_create_row_errors_and_idempotent(self, admin, setup):
        from academic.models import Course, CourseOffering

        client = _client(admin)
        resp = client.post("/api/bulk-import/courses/",
                           {"file": self._csv(setup)}, format="multipart")
        assert resp.status_code == 200, resp.content
        assert resp.data["created_count"] == 1
        assert resp.data["error_count"] == 2
        assert {e["row"] for e in resp.data["errors"]} == {3, 4}

        course = Course.objects.get(code=f"DGR{suffix(setup)}")
        assert course.program_id == setup["program"].id
        assert CourseOffering.objects.filter(
            course=course, term=setup["term"]).count() == 1

        # Re-run: same code updates, never duplicates course or offering.
        resp = client.post("/api/bulk-import/courses/",
                           {"file": self._csv(setup)}, format="multipart")
        assert resp.status_code == 200, resp.content
        assert resp.data["created_count"] == 0
        assert resp.data["updated_count"] == 1
        assert Course.objects.filter(code=course.code).count() == 1
        assert CourseOffering.objects.filter(course=course).count() == 1

    def test_batch_create_requires_course_create_permission(self, setup, db):
        student = _user("p3bstudent", "student")
        resp = _client(student).post(
            "/api/bulk-import/courses/", {"file": self._csv(setup)},
            format="multipart")
        assert resp.status_code == 403


def suffix(setup):
    return setup["suffix"]


class TestBatchUserDeletion:
    def test_deactivate_with_safeguards(self, admin, db):
        victim = _user("p3victim", "student")
        superadmin = _user("p3super", "platform_admin", is_superuser=True)
        client = _client(admin)

        # Confirmation is mandatory.
        resp = client.post("/api/admin/users/batch-delete/",
                           {"user_ids": [victim.id]}, format="json")
        assert resp.status_code == 400

        resp = client.post("/api/admin/users/batch-delete/", {
            "user_ids": [victim.id, admin.id, superadmin.id, 999999],
            "confirm": True,
        }, format="json")
        assert resp.status_code == 200, resp.content
        assert resp.data["deactivated_count"] == 1
        assert resp.data["error_count"] == 3
        victim.refresh_from_db(); admin.refresh_from_db()
        superadmin.refresh_from_db()
        assert victim.is_active is False
        assert admin.is_active is True
        assert superadmin.is_active is True

    def test_permanent_requires_platform_admin(self, admin, db):
        victim = _user("p3perm", "student")
        resp = _client(admin).post("/api/admin/users/batch-delete/", {
            "user_ids": [victim.id], "confirm": True, "permanent": True,
        }, format="json")
        assert resp.status_code == 403
        assert CustomUser.objects.filter(id=victim.id).exists()

        platform = _user("p3platform", "platform_admin", is_superuser=True)
        resp = _client(platform).post("/api/admin/users/batch-delete/", {
            "user_ids": [victim.id], "confirm": True, "permanent": True,
        }, format="json")
        assert resp.status_code == 200, resp.content
        assert resp.data["deleted_count"] == 1
        assert not CustomUser.objects.filter(id=victim.id).exists()

    def test_last_active_admin_protected(self, db):
        # A user_admin (manage users, not an institution admin) cannot
        # remove the sole institution_admin.
        user_admin = _user("p3uadmin", "user_admin")
        sole_admin = _user("p3sole", "institution_admin")
        resp = _client(user_admin).post("/api/admin/users/batch-delete/", {
            "user_ids": [sole_admin.id], "confirm": True,
        }, format="json")
        assert resp.status_code == 200, resp.content
        assert resp.data["deactivated_count"] == 0
        assert "last active administrator" in str(resp.data["errors"])
        sole_admin.refresh_from_db()
        assert sole_admin.is_active is True


# ── 7. TOE seed roles ─────────────────────────────────────────────────

TOE_SLUGS = {
    "accountable_manager", "head_of_training", "quality_manager",
    "examination_manager", "chief_instructor", "assessor",
    "invigilator", "auditor",
}


class TestToeRoles:
    def test_seed_twice_no_duplicates_and_roles_listed(self, admin, db):
        from accounts.models.role import Role
        from accounts.services.role_catalogue import seed_toe_roles

        first = seed_toe_roles()
        second = seed_toe_roles()
        assert first["total"] == 11
        assert second["created"] == 0
        for slug in TOE_SLUGS | {"instructor", "examiner", "student"}:
            assert Role.objects.filter(slug=slug).count() == 1, slug
        assert Role.objects.get(slug="student").name == "Learner (Student)"

        resp = _client(admin).get("/api/admin/roles/catalogue/")
        assert resp.status_code == 200, resp.content
        listed = {r["slug"]: r for r in resp.data["system_roles"]}
        for slug in TOE_SLUGS:
            assert slug in listed, slug
            assert listed[slug]["permissions"], slug
        assert listed["head_of_training"]["name"] == "Head of Training"

    def test_toe_roles_assignable_with_permissions(self, db):
        from core_platform.rbac import Permission, has_permission

        choices = {slug for slug, _ in CustomUser.ROLE_CHOICES}
        assert TOE_SLUGS <= choices
        head = _user("p3head", "head_of_training")
        assert has_permission(head, Permission.COURSE_CREATE)
        assert not has_permission(head, Permission.COURSE_DELETE)
        invigilator = _user("p3invig", "invigilator")
        assert has_permission(invigilator, Permission.ASSESSMENT_VIEW)
        assert not has_permission(invigilator, Permission.ASSESSMENT_GRADE)
        auditor = _user("p3auditor", "auditor")
        assert has_permission(auditor, Permission.AUDIT_EXPORT)
        assert not has_permission(auditor, Permission.COURSE_EDIT)
