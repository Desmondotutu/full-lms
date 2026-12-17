"""
API tests for the platform-admin dashboard payload (GET /api/dashboard/summary/).

Pins the exact JSON contract consumed by the frontend `PlatformDashboardData`
interface (frontend/src/api/dashboard.ts):

    role                   == "platform_admin"
    counts.keys()          == {total_users, total_courses, total_offerings,
                               total_enrollments, active_enrollments}
    recent_users[].keys()  == {id, email, role, is_active}

Regression guard: the payload was previously only verified by executing the
view directly; any drift between the backend and the TypeScript interface now
fails here.
"""

import uuid
from datetime import date

import pytest
from rest_framework.test import APIClient

from academic.models import (
    AcademicSession,
    Course,
    CourseOffering,
    Enrollment,
    Institution,
    Term,
)
from accounts.models.custom_user import CustomUser

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "TestPass123!"
DASHBOARD_URL = "/api/dashboard/summary/"

EXPECTED_COUNTS = {
    "total_users",
    "total_courses",
    "total_offerings",
    "total_enrollments",
    "active_enrollments",
}
EXPECTED_RECENT_USER_KEYS = {"id", "email", "role", "is_active"}


def _user(prefix, role, **extra):
    suffix = uuid.uuid4().hex[:8]
    return CustomUser.objects.create_user(
        email=f"{prefix}_{suffix}@aviatolms.com",
        password=TEST_PASSWORD,
        first_name=prefix.title(),
        last_name="Dashboard",
        role=role,
        is_active=True,
        **extra,
    )


def _client(user):
    c = APIClient(SERVER_NAME=TEST_DOMAIN)
    c.force_authenticate(user)
    return c


@pytest.fixture
def world(db):
    """One course, one offering, an instructor, a platform admin and two students."""
    inst = Institution.objects.create(name="Dashboard Inst", short_name="DI")
    session = AcademicSession.objects.create(
        institution=inst,
        name="2026",
        start_date=date(2026, 1, 1),
        end_date=date(2026, 12, 31),
        is_current=True,
    )
    term = Term.objects.create(
        session=session,
        name="Fall 2026",
        code="FA26",
        start_date=date(2026, 9, 1),
        end_date=date(2026, 12, 20),
        registration_open=date(2026, 8, 1),
        registration_close=date(2026, 9, 15),
        add_deadline=date(2026, 9, 10),
        drop_deadline=date(2026, 9, 20),
        grade_submission_deadline=date(2026, 12, 20),
    )
    instructor = _user("instr", "instructor")
    course = Course.objects.create(
        code="DB101",
        title="Dashboard 101",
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
    platform = _user("pa", "platform_admin")
    s1 = _user("stud", "student")
    s2 = _user("stud", "student")
    Enrollment.objects.create(
        student=s1,
        course_offering=offering,
        status="active",
        enrollment_source="test",
    )
    # Dropped enrollment: counts in total_enrollments but not active_enrollments.
    Enrollment.objects.create(
        student=s2,
        course_offering=offering,
        status="dropped",
        enrollment_source="test",
    )
    return {
        "platform": platform,
        "instructor": instructor,
        "students": (s1, s2),
        "course": course,
        "offering": offering,
    }


class TestPlatformDashboardPayload:
    def test_contract_matches_frontend_interface(self, world):
        resp = _client(world["platform"]).get(DASHBOARD_URL)
        assert resp.status_code == 200, f"/api/dashboard/summary/ returned {resp.status_code}"
        payload = resp.data

        assert payload["role"] == "platform_admin"
        assert set(payload["counts"].keys()) == EXPECTED_COUNTS
        assert payload["recent_users"], "recent_users must not be empty"
        assert set(payload["recent_users"][0].keys()) == EXPECTED_RECENT_USER_KEYS

    def test_counts_reflect_created_data(self, world):
        payload = _client(world["platform"]).get(DASHBOARD_URL).data

        counts = payload["counts"]
        assert counts["total_courses"] == 1
        assert counts["total_offerings"] == 1
        assert counts["total_enrollments"] == 2
        assert counts["active_enrollments"] == 1
        # platform admin + instructor + 2 students, all active & non-global
        assert counts["total_users"] == 4

    def test_recent_users_list_active_users(self, world):
        payload = _client(world["platform"]).get(DASHBOARD_URL).data

        recent = payload["recent_users"]
        assert len(recent) == 4
        emails = {u["email"] for u in recent}
        assert world["platform"].email in emails
        assert world["students"][0].email in emails
        assert all(u["is_active"] is True for u in recent)

    def test_non_platform_admin_cannot_read_platform_dashboard(self, world):
        """Role-aware routing: a student gets the student dashboard, not platform data."""
        student = world["students"][0]
        payload = _client(student).get(DASHBOARD_URL).data
        assert payload["role"] == "student"
        assert "counts" not in payload
