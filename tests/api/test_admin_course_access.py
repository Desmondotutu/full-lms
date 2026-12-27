"""Administrator course-wide access (superadmin empty-gradebook regression).

platform_admin (super role) and institution_admin must open every course —
gradebook grid/categories/settings, modules — without a per-course
assignment, and must be staff in it (the grid and its controls gate on
``is_staff``). Student/instructor scoping is unchanged: no enrollment /
no assignment still means 403.
"""
import uuid
from datetime import date

import pytest
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser

TEST_DOMAIN = "test.localhost"
TEST_PASSWORD = "TestPass123!"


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
    client = APIClient(SERVER_NAME=TEST_DOMAIN)
    client.force_authenticate(user)
    return client


@pytest.fixture
def setup(db):
    from academic.models import (
        AcademicSession,
        Course,
        CourseOffering,
        Enrollment,
        Institution,
        Term,
    )
    suffix = uuid.uuid4().hex[:6]
    inst = Institution.objects.create(
        name=f"ACA Inst {suffix}", short_name=f"ACA{suffix}")
    session = AcademicSession.objects.create(
        institution=inst, name="2026", start_date=date(2026, 1, 1),
        end_date=date(2026, 12, 31), is_current=True,
    )
    term = Term.objects.create(
        session=session, name="Fall 2026", code=f"ACA{suffix}",
        start_date=date(2026, 9, 1), end_date=date(2026, 12, 20),
        registration_open=date(2026, 8, 1), registration_close=date(2026, 9, 15),
        add_deadline=date(2026, 9, 10), drop_deadline=date(2026, 9, 20),
        grade_submission_deadline=date(2026, 12, 20),
    )
    course = Course.objects.create(
        institution=inst, code=f"ACA{suffix}", title="Admin Access Course",
        credits=3,
    )
    instructor = _user("acainstructor", "instructor")
    offering = CourseOffering.objects.create(
        course=course, term=term, section="01",
        instructor=instructor, status="open",
    )
    student = _user("acastudent", "student")
    Enrollment.objects.create(
        student=student, course_offering=offering, status="active")
    return {"course": course, "offering": offering, "student": student}


def _course_scoped_urls(setup):
    course, offering = setup["course"], setup["offering"]
    return [
        f"/api/v1/modules/?course_id={course.id}",
        f"/api/v1/grade-categories/?offering_id={offering.id}",
        f"/api/v1/gradebook-settings/?offering_id={offering.id}",
        f"/api/v1/assessment-components/?offering_id={offering.id}",
        f"/api/v1/offerings/{offering.id}/gradebook/report/",
    ]


@pytest.mark.parametrize("role", ["platform_admin", "institution_admin"])
def test_admin_opens_unassigned_course(setup, role):
    """Admin with no assignment/enrollment: every course endpoint 200."""
    admin = _user(f"aca{role}", role)
    client = _client(admin)
    for url in _course_scoped_urls(setup):
        response = client.get(url)
        assert response.status_code == 200, (role, url, response.status_code)


@pytest.mark.parametrize("role", ["platform_admin", "institution_admin"])
def test_admin_is_staff_in_every_course(setup, role):
    """is_staff drives the gradebook grid + controls; admins must hold it."""
    from academic.services.course_access import (
        accessible_course_ids,
        course_access,
    )
    admin = _user(f"acastaff{role}", role)
    access = course_access(admin, setup["course"].id)
    assert access.is_member and access.is_staff
    assert accessible_course_ids(admin) is None  # unrestricted


def test_admin_gradebook_grid_lists_students(setup):
    """The report returns the staff grid (all students), not an own-report."""
    admin = _user("acagrid", "platform_admin")
    response = _client(admin).get(
        f"/api/v1/offerings/{setup['offering'].id}/gradebook/report/")
    assert response.status_code == 200
    student_ids = [row["student"] for row in response.data["students"]]
    assert setup["student"].id in student_ids


def test_unenrolled_student_still_403(setup):
    outsider = _user("acaoutsider", "student")
    client = _client(outsider)
    for url in _course_scoped_urls(setup):
        assert client.get(url).status_code == 403, url


def test_unassigned_instructor_still_403(setup):
    outsider = _user("acaotherinst", "instructor")
    client = _client(outsider)
    for url in _course_scoped_urls(setup):
        assert client.get(url).status_code == 403, url
