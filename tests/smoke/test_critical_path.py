"""
DEC-20: Critical-path smoke tests.

Runs against the real local stack: Postgres localhost:5433 + Redis localhost:6379.
All tests use the single public schema — there are no tenant schemas in the
single-app switch.
"""
import uuid

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import connection
from rest_framework.test import APIClient

User = get_user_model()

SMOKE_PASSWORD = "SmokeTest123!"
TEST_DOMAIN = "test.localhost"  # used for APIClient SERVER_NAME only


def _unique_email(prefix: str = "user") -> str:
    return f"{prefix}_{uuid.uuid4().hex[:8]}@smoke.test"


@pytest.fixture(autouse=True)
def _db(db):
    """Every smoke test exercises the real data path — grant DB access."""


# ═══════════════════════════════════════════════════════════════════════════════
# 1. User Lifecycle
# ═══════════════════════════════════════════════════════════════════════════════


class TestUserLifecycle:
    """Create users, assign roles, log in, update profile."""

    def test_create_users_all_roles(self):
        """Create one user per LMS role."""
        # `registrar`/`observer` retired into `transcript_officer`/`guest`
        # (docs/role_extract_for_reference.txt Part VII).
        roles = [
            "institution_admin", "instructor", "student",
            "transcript_officer", "guest",
        ]
        users = {}
        for role in roles:
            email = _unique_email(f"role_{role}")
            user = User.objects.create_user(
                email=email,
                password=SMOKE_PASSWORD,
                first_name=role.replace("_", " ").title(),
                last_name="SmokeTest",
                role=role,
                is_active=True,
            )
            users[role] = user
            assert user.id is not None
            assert user.check_password(SMOKE_PASSWORD)
        assert len(users) == 5

    def test_login_via_api(self):
        """Session login cycle: CSRF → login → /me → logout."""
        email = _unique_email("api_login")
        User.objects.create_user(
            email=email, password=SMOKE_PASSWORD,
            first_name="API", last_name="Login", role="student", is_active=True,
        )

        client = APIClient(SERVER_NAME=TEST_DOMAIN)
        resp = client.get("/api/auth/csrf/")
        assert resp.status_code == 200, f"CSRF returned {resp.status_code}"
        assert "csrftoken" in resp.cookies

        login_resp = client.post(
            "/api/auth/login/",
            {"email": email, "password": SMOKE_PASSWORD},
            format="json",
        )
        assert login_resp.status_code == 200, f"Login failed: {login_resp.status_code}"

        me_resp = client.get("/api/auth/me/")
        assert me_resp.status_code == 200
        assert me_resp.data["email"] == email

        logout_resp = client.post("/api/auth/logout/")
        assert logout_resp.status_code == 200

    def test_profile_update(self):
        """PATCH /api/auth/me/update/ changes first_name."""
        email = _unique_email("profile")
        User.objects.create_user(
            email=email, password=SMOKE_PASSWORD,
            first_name="Original", last_name="Name", role="student", is_active=True,
        )
        client = APIClient(SERVER_NAME=TEST_DOMAIN)
        client.get("/api/auth/csrf/")
        login_resp = client.post(
            "/api/auth/login/", {"email": email, "password": SMOKE_PASSWORD}, format="json",
        )
        assert login_resp.status_code == 200, f"Login failed: {login_resp.status_code}"

        resp = client.patch("/api/auth/me/update/", {"first_name": "Updated"}, format="json")
        assert resp.status_code == 200, f"Update returned {resp.status_code}"
        assert resp.data["first_name"] == "Updated"


# ═══════════════════════════════════════════════════════════════════════════════
# 2. Academic Reference Data
# ═══════════════════════════════════════════════════════════════════════════════


class TestAcademicData:
    """Create institution → session → term → program → course → offering chain."""

    def test_create_institution_session_term_program_course_offering(self):
        from academic.models import (
            AcademicSession, Course, CourseOffering,
            Institution, Program, Term,
        )

        inst = Institution.objects.create(
            name="Smoke University", short_name="SMU",
        )
        assert inst.id is not None

        session = AcademicSession.objects.create(
            institution=inst,
            name="Academic Year 2026-2027",
            code="AY2026-27",
            start_date="2026-09-01",
            end_date="2027-06-15",
        )

        term = Term.objects.create(
            session=session,
            name="Fall Semester 2026",
            code="FA2026",
            term_type="semester",
            start_date="2026-09-01",
            end_date="2026-12-15",
            registration_open="2026-07-01",
            registration_close="2026-08-30",
            add_deadline="2026-09-10",
            drop_deadline="2026-09-20",
            grade_submission_deadline="2027-01-05",
        )
        assert term.id is not None

        program = Program.objects.create(
            name="Smoke Linguistics",
            code="SL",
            institution=inst,
            program_type="bachelor",
            total_credits_required=120,
        )
        assert program.id is not None

        course = Course.objects.create(
            code="SMK101",
            title="Introduction to Smoke Testing",
            institution=inst,
            credits=3,
        )
        assert course.id is not None

        offering = CourseOffering.objects.create(
            course=course,
            term=term,
            section="01",
            status="open",
        )
        assert offering.id is not None

    def test_instructor_and_student_users_create(self):
        """Instructor and student users can be created and have correct roles."""
        instructor = User.objects.create_user(
            email=_unique_email("instr"), password=SMOKE_PASSWORD,
            first_name="Instructor", last_name="Smoke", role="instructor", is_active=True,
        )
        student = User.objects.create_user(
            email=_unique_email("stud"), password=SMOKE_PASSWORD,
            first_name="Student", last_name="Smoke", role="student", is_active=True,
        )
        assert instructor.role == "instructor"
        assert student.role == "student"


# ═══════════════════════════════════════════════════════════════════════════════
# 3. API Auth Flow
# ═══════════════════════════════════════════════════════════════════════════════


class TestAPIAuthFlow:
    """End-to-end API auth path with protected endpoints."""

    def test_authenticated_can_access_protected_endpoints(self):
        """Student logs in and accesses courses, srs decks — all return 200."""
        email = _unique_email("api_protected")
        User.objects.create_user(
            email=email, password=SMOKE_PASSWORD,
            first_name="Protected", last_name="Test", role="student", is_active=True,
        )
        client = APIClient(SERVER_NAME=TEST_DOMAIN)
        client.get("/api/auth/csrf/")
        login_resp = client.post(
            "/api/auth/login/", {"email": email, "password": SMOKE_PASSWORD}, format="json",
        )
        assert login_resp.status_code == 200, f"Login failed: {login_resp.status_code}"

        for url in [
            "/api/courses/",
            "/api/srs/decks/",
            "/api/analytics/snapshots/",
        ]:
            resp = client.get(url)
            assert resp.status_code == 200, f"{url} returned {resp.status_code}"

    def test_unauthenticated_rejected(self):
        """No session → protected endpoints return 401/403."""
        client = APIClient(SERVER_NAME=TEST_DOMAIN)
        for url in ["/api/courses/", "/api/srs/decks/"]:
            resp = client.get(url)
            assert resp.status_code in (401, 403), f"{url} returned {resp.status_code}"


# ═══════════════════════════════════════════════════════════════════════════════
# 4. Health Checks
# ═══════════════════════════════════════════════════════════════════════════════


class TestHealthChecks:
    """System health components respond correctly."""

    def test_health_endpoint(self):
        """GET /health/ returns 200 via public-schema fallback."""
        client = APIClient(SERVER_NAME="localhost")
        resp = client.get("/health/")
        assert resp.status_code == 200, f"/health/ returned {resp.status_code}"

    def test_database_connectivity(self):
        """DB responds to SELECT 1."""
        with connection.cursor() as c:
            c.execute("SELECT 1")
            assert c.fetchone()[0] == 1

    def test_celery_task_executes_eagerly_without_worker(self):
        """A real task dispatched with .delay() runs its body inline.

        The suite forces eager mode (tests/conftest.py celery_eager_mode),
        so no broker/worker is needed and this never skips: a live worker
        is deployment, but the task body is code and gets verified. This
        replaces the old worker-ping smoke test, which skipped whenever
        no worker happened to be running.
        """
        from academic.tasks import freeze_completed_offerings
        from flexicash.celery import app as celery_app

        assert celery_app.conf.task_always_eager is True
        result = freeze_completed_offerings.delay()
        assert result.successful()
        summary = result.get()
        assert summary["frozen_count"] == len(summary["frozen_offering_ids"])

    def test_platform_info_endpoint(self):
        """GET /api/platform-info/ returns public info."""
        client = APIClient(SERVER_NAME=TEST_DOMAIN)
        resp = client.get("/api/platform-info/")
        assert resp.status_code == 200, f"/api/platform-info/ returned {resp.status_code}"
        data = resp.json()
        assert "organization_name" in data
        assert "brand_color" in data
