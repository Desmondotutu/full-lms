"""
P0c peer-review surface — received feedback + settings PATCH.

The student-facing panel needs two things the original row-#32 API did
not provide evidence for:

* ``GET /api/peer-reviews/received/`` — a student reads the submitted
  reviews of their *own* attempt, anonymized (no reviewer identity),
  pending reviews withheld.
* ``PATCH /api/assessments/{id}/`` accepting ``peer_review_enabled`` /
  ``peer_review_count`` so staff can toggle peer review from the panel.
"""

from __future__ import annotations

import datetime
import uuid
from decimal import Decimal

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models.custom_user import CustomUser

TEST_DOMAIN = "test.localhost"


def _user(prefix, role):
    suffix = uuid.uuid4().hex[:8]
    return CustomUser.objects.create_user(
        email=f"{prefix}_{suffix}@aviatolms.com",
        password="PeerReviewTest123!", first_name=prefix.title(),
        last_name="Tester", role=role, is_active=True,
    )


def _client(user):
    client = APIClient(SERVER_NAME=TEST_DOMAIN)
    client.force_authenticate(user)
    return client


@pytest.fixture
def instructor(db):
    return _user("prrinstr", "instructor")


@pytest.fixture
def students(db):
    return [_user(f"prrstudent{i}", "student") for i in range(3)]


@pytest.fixture
def course(db, instructor, students):
    """An offering with three submitted attempts on one assessment."""
    from academic.models import Course, CourseOffering, Enrollment
    from academic.models.institution import AcademicSession, Institution, Term
    from assessment.models import Assessment, AssessmentAttempt

    suffix = uuid.uuid4().hex[:6]
    institution = Institution.objects.create(
        name=f"PRR Inst {suffix}", short_name=f"PR{suffix}")
    session = AcademicSession.objects.create(
        institution=institution, name="2026",
        start_date=datetime.date(2026, 1, 1),
        end_date=datetime.date(2026, 12, 31), is_current=True)
    term = Term.objects.create(
        session=session, name="Fall 2026", code=f"PR{suffix}",
        start_date=datetime.date(2026, 9, 1),
        end_date=datetime.date(2026, 12, 20),
        registration_open=datetime.date(2026, 8, 1),
        registration_close=datetime.date(2026, 9, 15),
        add_deadline=datetime.date(2027, 9, 10),
        drop_deadline=datetime.date(2027, 9, 20),
        grade_submission_deadline=datetime.date(2027, 12, 20))
    course = Course.objects.create(
        code=f"PR{suffix}", title="Peer Review Paper",
        institution=institution, credits=3)
    offering = CourseOffering.objects.create(
        course=course, term=term, section="01", instructor=instructor,
        status="open", capacity=30)
    for student in students:
        Enrollment.objects.create(
            student=student, course_offering=offering, status="active",
            enrollment_source="test")

    assessment = Assessment.objects.create(
        course_offering=offering, title="Peer Reviewed Exam",
        total_points=Decimal("30"), passing_score_pct=Decimal("50"),
        max_attempts=1, status="published", created_by=instructor,
        peer_review_enabled=True, peer_review_count=2)
    now = timezone.now()
    attempts = [
        AssessmentAttempt.objects.create(
            assessment=assessment, student=student, attempt_number=1,
            status="submitted", started_at=now - datetime.timedelta(hours=3),
            deadline_at=now, submitted_at=now - datetime.timedelta(hours=1))
        for student in students
    ]
    return {"assessment": assessment, "attempts": attempts,
            "offering": offering}


@pytest.fixture
def reviews(db, course, students):
    """Student 0's attempt: one submitted + one pending review.

    Student 1's attempt: one submitted review (must not leak to 0).
    """
    from assessment.models import PeerReview

    assessment = course["assessment"]
    attempts = course["attempts"]
    submitted = PeerReview.objects.create(
        assessment=assessment, reviewer=students[1],
        reviewee_attempt=attempts[0], status="submitted",
        score=Decimal("24.50"), rubric_scores={"7": 9},
        comments="Clear structure, thin evidence.",
        submitted_at=timezone.now())
    pending = PeerReview.objects.create(
        assessment=assessment, reviewer=students[2],
        reviewee_attempt=attempts[0], status="pending")
    other = PeerReview.objects.create(
        assessment=assessment, reviewer=students[0],
        reviewee_attempt=attempts[1], status="submitted",
        score=Decimal("10.00"), comments="Not yours to read.",
        submitted_at=timezone.now())
    return {"submitted": submitted, "pending": pending, "other": other}


class TestReceivedFeedback:
    def test_received_returns_only_submitted_reviews_of_own_attempt(
            self, course, students, reviews):
        response = _client(students[0]).get("/api/peer-reviews/received/")
        assert response.status_code == 200, response.data
        rows = response.data
        assert [row["review_id"] for row in rows] == [reviews["submitted"].id]
        row = rows[0]
        assert row["assessment_id"] == course["assessment"].id
        assert row["assessment_title"] == "Peer Reviewed Exam"
        assert row["attempt_id"] == course["attempts"][0].id
        assert row["score"] == "24.50"
        assert row["rubric_scores"] == {"7": 9}
        assert row["comments"] == "Clear structure, thin evidence."
        assert row["submitted_at"] is not None

    def test_received_hides_reviewer_identity(
            self, students, reviews):
        response = _client(students[0]).get("/api/peer-reviews/received/")
        assert response.status_code == 200, response.data
        row = response.data[0]
        assert "reviewer" not in row
        assert "reviewer_name" not in row
        assert students[1].get_full_name() not in str(response.data)
        assert students[1].email not in str(response.data)

    def test_received_assessment_filter_scopes_results(
            self, course, students, reviews):
        client = _client(students[0])
        hit = client.get(
            "/api/peer-reviews/received/",
            {"assessment": course["assessment"].id})
        assert [row["review_id"] for row in hit.data] == [
            reviews["submitted"].id]
        miss = client.get(
            "/api/peer-reviews/received/", {"assessment": 999999})
        assert miss.status_code == 200, miss.data
        assert miss.data == []

    def test_received_empty_when_no_feedback_yet(self, students, reviews):
        # Student 2 has no attempt reviews at all.
        response = _client(students[2]).get("/api/peer-reviews/received/")
        assert response.status_code == 200, response.data
        assert response.data == []


class TestPeerReviewSettingsPatch:
    def test_patch_toggles_peer_review_settings(
            self, course, instructor):
        assessment = course["assessment"]
        response = _client(instructor).patch(
            f"/api/assessments/{assessment.id}/",
            {"peer_review_enabled": False, "peer_review_count": 4},
            format="json")
        assert response.status_code == 200, response.data
        assert response.data["peer_review_enabled"] is False
        assert response.data["peer_review_count"] == 4
        assessment.refresh_from_db()
        assert assessment.peer_review_enabled is False
        assert assessment.peer_review_count == 4
