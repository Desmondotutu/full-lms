"""
DEC-20: Critical-path smoke tests.

Runs against the real local stack: Postgres localhost:5433 + Redis localhost:6379.
Uses the existing "test" tenant (created by conftest.py) for API/persistence tests,
and a fresh smoke_test schema for isolation verification.

Exercises:
  - Tenant lifecycle (create → provision → verify)
  - User Lifecycle (create, multi-role, login, profile update)
  - API auth flow (CSRF → login → session → access protected endpoints)
  - Academic reference data (institution → session → term → program → course → offering)
  - Tenant context isolation
  - Health checks (DB, Redis/Celery ping)
"""
import uuid

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import connection
from rest_framework.test import APIClient

User = get_user_model()

SMOKE_PASSWORD = "SmokeTest123!"
TEST_SCHEMA = "test"          # existing tenant from conftest
TEST_DOMAIN = "test.localhost"  # existing domain from conftest
SMOKE_SCHEMA_NEW = "smoke_test_new"  # temporary tenant for lifecycle/isolation


def _unique_email(prefix: str = "user") -> str:
    return f"{prefix}_{uuid.uuid4().hex[:8]}@smoke.test"


# ═══════════════════════════════════════════════════════════════════════════════
# Fixtures
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.fixture(scope="class")
def extra_schema(django_db_setup, django_db_blocker):
    """Create and provision a second tenant for isolation/lifecycle tests."""
    with django_db_blocker.unblock():
        from tenants.models import Tenant, Domain

        connection.set_schema_to_public()

        # Clean up leftovers
        Tenant.objects.filter(schema_name=SMOKE_SCHEMA_NEW).delete()
        with connection.cursor() as c:
            c.execute(f"DROP SCHEMA IF EXISTS {SMOKE_SCHEMA_NEW} CASCADE")
            c.execute(f"CREATE SCHEMA {SMOKE_SCHEMA_NEW}")

        tenant = Tenant.objects.create(
            schema_name=SMOKE_SCHEMA_NEW,
            subdomain=SMOKE_SCHEMA_NEW,
            organization_name="Smoke Test Org",
            organization_email="smoke@test.local",
            brand_color="#1a56db",
            is_active=True,
        )
        Domain.objects.create(
            tenant=tenant,
            domain=f"{SMOKE_SCHEMA_NEW}.localhost",
            is_primary=True,
        )
        call_command("migrate_schemas", schema=SMOKE_SCHEMA_NEW, interactive=False, verbosity=0)

    yield SMOKE_SCHEMA_NEW

    with django_db_blocker.unblock():
        connection.set_schema_to_public()
        Tenant.objects.filter(schema_name=SMOKE_SCHEMA_NEW).delete()
        Domain.objects.filter(tenant__schema_name=SMOKE_SCHEMA_NEW).delete()
        with connection.cursor() as c:
            c.execute(f"DROP SCHEMA IF EXISTS {SMOKE_SCHEMA_NEW} CASCADE")


# ═══════════════════════════════════════════════════════════════════════════════
# 1. Tenant Lifecycle
# ═══════════════════════════════════════════════════════════════════════════════


class TestTenantLifecycle:
    """Create → migrate → verify tenant."""

    @pytest.fixture(autouse=True)
    def setup_schema(self, extra_schema):
        connection.set_schema_to_public()

    def test_tenant_exists_and_has_tables(self, extra_schema):
        """Extra tenant was created and its schema has the expected tables."""
        from tenants.models import Tenant
        tenant = Tenant.objects.get(schema_name=extra_schema)
        assert tenant.organization_name == "Smoke Test Org"
        assert tenant.is_active is True

        connection.set_schema(extra_schema)
        with connection.cursor() as c:
            c.execute(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = %s ORDER BY table_name",
                [extra_schema],
            )
            tables = [row[0] for row in c.fetchall()]
        assert len(tables) > 10, f"Expected >10 tables, got {len(tables)}: {tables}"
        for required in ["accounts_customuser", "academic_course", "academic_institution"]:
            assert required in tables, f"Missing required table: {required}"


# ═══════════════════════════════════════════════════════════════════════════════
# 2. User Lifecycle (uses existing "test" tenant for API calls)
# ═══════════════════════════════════════════════════════════════════════════════


class TestUserLifecycle:
    """Create users, assign roles, log in, update profile."""

    @pytest.fixture(autouse=True)
    def setup_schema(self):
        connection.set_schema(TEST_SCHEMA)

    def test_create_users_all_roles(self):
        """Create one user per LMS role."""
        # `registrar`/`observer` retired into `transcript_officer`/`guest`
        # (docs/role_extract_for_reference.txt Part VII).
        roles = [
            "tenant_admin", "instructor", "student",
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
# 3. Academic Reference Data
# ═══════════════════════════════════════════════════════════════════════════════


class TestAcademicData:
    """Create institution → session → term → program → course → offering chain."""

    @pytest.fixture(autouse=True)
    def setup_schema(self):
        connection.set_schema(TEST_SCHEMA)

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
# 4. API Auth Flow (uses existing "test" tenant)
# ═══════════════════════════════════════════════════════════════════════════════


class TestAPIAuthFlow:
    """End-to-end API auth path with protected endpoints."""

    @pytest.fixture(autouse=True)
    def setup_schema(self):
        connection.set_schema(TEST_SCHEMA)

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
# 5. Health Checks
# ═══════════════════════════════════════════════════════════════════════════════


class TestHealthChecks:
    """System health components respond correctly."""

    @pytest.fixture(autouse=True)
    def setup_schema(self):
        connection.set_schema_to_public()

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

    def test_redis_connectivity(self):
        """Celery ping — workers may not be running locally; skip if none."""
        from flexicash.celery import app as celery_app
        result = celery_app.control.ping(timeout=5)
        if not result:
            pytest.skip("No Celery workers running locally")
        assert len(result) > 0, "Celery ping returned empty"

    def test_tenant_info_endpoint(self):
        """GET /api/tenant-info/ returns public info."""
        client = APIClient(SERVER_NAME=TEST_DOMAIN)
        resp = client.get("/api/tenant-info/")
        assert resp.status_code == 200, f"/api/tenant-info/ returned {resp.status_code}"
        data = resp.json()
        assert "organization_name" in data
        assert "brand_color" in data


# ═══════════════════════════════════════════════════════════════════════════════
# 6. Tenant Isolation
# ═══════════════════════════════════════════════════════════════════════════════


class TestTenantIsolationSmoke:
    """Verify schema-scoped data isolation basics."""

    def test_test_schema_has_no_extra_users(self, extra_schema):
        """The new extra tenant starts with zero users (no leakage from test tenant)."""
        connection.set_schema(extra_schema)
        assert User.objects.count() == 0, "Extra tenant should have no users initially"

    def test_test_users_not_visible_in_public(self, extra_schema):
        """Users created in extra tenant are NOT visible from public schema."""
        connection.set_schema(extra_schema)
        User.objects.create_user(
            email=_unique_email("isolated"), password=SMOKE_PASSWORD,
            first_name="Isolated", last_name="User", role="student", is_active=True,
        )

        connection.set_schema_to_public()
        public_users = User.objects.all()
        smoke_emails = [u.email for u in public_users if "isolated" in u.email]
        assert len(smoke_emails) == 0, (
            f"Extra tenant user leaked into public schema! Found: {smoke_emails}"
        )
