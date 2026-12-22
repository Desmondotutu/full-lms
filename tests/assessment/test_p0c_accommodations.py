"""
P0c — accommodations surface: student scoping, staff-only writes, and
the assessment-detail summary the pre-start screen reads.

Before this, /api/accommodations/ was authenticated-only with no
queryset scoping: any student could list every classmate's
accommodations (reasons included) and grant themselves extra time.
These tests pin the fix, plus `my_accommodations` /
`effective_time_limit_minutes` on the assessment detail.
"""

from __future__ import annotations

import datetime
import uuid
from decimal import Decimal

import pytest
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser

pytestmark = pytest.mark.django_db

TEST_DOMAIN = "test.localhost"
ACCOM_URL = "/api/accommodations/"


def _user(prefix, role):
    suffix = uuid.uuid4().hex[:8]
    return CustomUser.objects.create_user(
        email=f"{prefix}_{suffix}@aviatolms.com",
        password="test-pass-123",
        role=role, is_active=True,
    )


def _client(user):
    client = APIClient(SERVER_NAME=TEST_DOMAIN)
    client.force_authenticate(user)
    return client


def _rows(response):
    data = response.data
    return data["results"] if isinstance(data, dict) else data


@pytest.fixture
def instructor(db):
    return _user("p0cinstr", "instructor")


@pytest.fixture
def student(db):
    return _user("p0cstud", "student")


@pytest.fixture
def other_student(db):
    return _user("p0cother", "student")


@pytest.fixture
def setup(db, instructor, student, other_student):
    from academic.models import Course, CourseOffering, Enrollment
    from academic.models.institution import AcademicSession, Institution, Term
    from assessment.models import Assessment, AssessmentAccommodation

    suffix = uuid.uuid4().hex[:6]
    institution = Institution.objects.create(
        name=f"P0C Inst {suffix}", short_name=f"P{suffix}")
    session = AcademicSession.objects.create(
        institution=institution, name="2026",
        start_date=datetime.date(2026, 1, 1),
        end_date=datetime.date(2026, 12, 31), is_current=True)
    term = Term.objects.create(
        session=session, name="Fall 2026", code=f"P{suffix}",
        start_date=datetime.date(2026, 9, 1),
        end_date=datetime.date(2026, 12, 20),
        registration_open=datetime.date(2026, 8, 1),
        registration_close=datetime.date(2026, 9, 15),
        add_deadline=datetime.date(2027, 9, 10),
        drop_deadline=datetime.date(2027, 9, 20),
        grade_submission_deadline=datetime.date(2027, 12, 20))
    course = Course.objects.create(
        code=f"P{suffix}", title="Accommodations 101",
        institution=institution, credits=3)
    offering = CourseOffering.objects.create(
        course=course, term=term, section="01", instructor=instructor,
        status="open", capacity=30,
        accommodation_extra_time_minutes=10)
    for learner in (student, other_student):
        Enrollment.objects.create(
            student=learner, course_offering=offering, status="active",
            enrollment_source="test")
    assessment = Assessment.objects.create(
        course_offering=offering, title="Midterm",
        total_points=Decimal("100"), passing_score_pct=Decimal("70"),
        time_limit_minutes=60, max_attempts=1, status="published",
        created_by=instructor, assignment_type="knowledge")
    mine = AssessmentAccommodation.objects.create(
        assessment=assessment, student=student,
        accommodation_type="extra_time_pct", value="50",
        reason="Documented need", approved_by=instructor)
    theirs = AssessmentAccommodation.objects.create(
        assessment=assessment, student=other_student,
        accommodation_type="separate_room", value="",
        reason="Private reason", approved_by=instructor)
    return {"offering": offering, "assessment": assessment,
            "mine": mine, "theirs": theirs}


def test_student_lists_only_own_accommodations(setup, student):
    response = _client(student).get(
        ACCOM_URL, {"assessment_id": setup["assessment"].id})
    assert response.status_code == 200
    rows = _rows(response)
    assert [row["id"] for row in rows] == [setup["mine"].id]


def test_student_id_filter_cannot_widen_student_scope(
        setup, student, other_student):
    response = _client(student).get(
        ACCOM_URL, {"student_id": other_student.id})
    assert response.status_code == 200
    assert _rows(response) == []


def test_student_cannot_retrieve_classmates_accommodation(setup, student):
    response = _client(student).get(f"{ACCOM_URL}{setup['theirs'].id}/")
    assert response.status_code == 404


def test_staff_lists_all_and_can_filter_by_student(
        setup, instructor, student):
    client = _client(instructor)
    response = client.get(
        ACCOM_URL, {"assessment_id": setup["assessment"].id})
    assert {row["id"] for row in _rows(response)} == {
        setup["mine"].id, setup["theirs"].id}
    response = client.get(ACCOM_URL, {"student_id": student.id})
    assert [row["id"] for row in _rows(response)] == [setup["mine"].id]


def test_student_cannot_grant_or_change_accommodations(
        setup, student, other_student):
    client = _client(student)
    created = client.post(ACCOM_URL, {
        "assessment": setup["assessment"].id,
        "student": student.id,
        "accommodation_type": "extra_time_fixed",
        "value": "120",
    }, format="json")
    assert created.status_code == 403
    patched = client.patch(
        f"{ACCOM_URL}{setup['mine'].id}/", {"value": "200"}, format="json")
    assert patched.status_code == 403
    deleted = client.delete(f"{ACCOM_URL}{setup['mine'].id}/")
    assert deleted.status_code == 403
    setup["mine"].refresh_from_db()
    assert setup["mine"].value == "50"


def test_staff_can_create_update_delete(setup, instructor, other_student):
    client = _client(instructor)
    created = client.post(ACCOM_URL, {
        "assessment": setup["assessment"].id,
        "student": other_student.id,
        "accommodation_type": "extra_time_fixed",
        "value": "15",
        "reason": "Approved",
    }, format="json")
    assert created.status_code == 201
    assert created.data["approved_by"] == instructor.id
    row_id = created.data["id"]
    patched = client.patch(
        f"{ACCOM_URL}{row_id}/", {"value": "20"}, format="json")
    assert patched.status_code == 200
    assert patched.data["value"] == "20"
    assert client.delete(f"{ACCOM_URL}{row_id}/").status_code == 204


def test_assessment_detail_summarises_own_accommodations(
        setup, student, other_student):
    url = f"/api/assessments/{setup['assessment'].id}/"
    data = _client(student).get(url).data
    assert data["my_accommodations"] == [
        {"accommodation_type": "extra_time_pct", "value": "50"}]
    # 60 base + 50% = 90, + 10 offering-wide minutes = 100.
    assert data["effective_time_limit_minutes"] == 100

    # A classmate sees only their own row and no extra-time effect
    # (separate room does not change the limit; offering minutes do).
    data = _client(other_student).get(url).data
    assert data["my_accommodations"] == [
        {"accommodation_type": "separate_room", "value": ""}]
    assert data["effective_time_limit_minutes"] == 70
