"""
Sprint 27 — editing an anonymous mark leaves an audit trail
(Mapping §15.1 row #3).

Blackboard's gap was "anonymous grading editing: cannot edit after
submit". The platform already allows the edit (moderation override /
return-for-re-mark); what was missing is that the edit left no *audit
event* — only a workflow row. These tests pin the event: actor, the
mark's movement, and whose mark it was, even when the marker themselves
could not see whose it was.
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
def instructor(db):
    return _user("mainstr", "instructor")


@pytest.fixture
def moderator(db):
    return _user("moderator", "institution_admin")


@pytest.fixture
def marking(db, instructor):
    """A blind manual marking on a real attempt."""
    from academic.models import Course, CourseOffering, Enrollment
    from academic.models.institution import AcademicSession, Institution, Term
    from assessment.models import (
        Assessment,
        AssessmentAttempt,
        AttemptAnswer,
        AttemptSnapshot,
        ManualMarking,
        Question,
        QuestionVersion,
    )

    suffix = uuid.uuid4().hex[:6]
    student = _user("mastudent", "student")
    institution = Institution.objects.create(name=f"MA Inst {suffix}", short_name=f"MA{suffix}")
    session = AcademicSession.objects.create(
        institution=institution,
        name="2026",
        start_date=datetime.date(2026, 1, 1),
        end_date=datetime.date(2026, 12, 31),
        is_current=True,
    )
    term = Term.objects.create(
        session=session,
        name="Fall 2026",
        code=f"MA{suffix}",
        start_date=datetime.date(2026, 9, 1),
        end_date=datetime.date(2026, 12, 20),
        registration_open=datetime.date(2026, 8, 1),
        registration_close=datetime.date(2026, 9, 15),
        add_deadline=datetime.date(2027, 9, 10),
        drop_deadline=datetime.date(2027, 9, 20),
        grade_submission_deadline=datetime.date(2027, 12, 20),
    )
    course = Course.objects.create(
        code=f"MA{suffix}", title="Essay Paper", institution=institution, credits=3
    )
    offering = CourseOffering.objects.create(
        course=course, term=term, section="01", instructor=instructor, status="open", capacity=10
    )
    Enrollment.objects.create(
        student=student, course_offering=offering, status="active", enrollment_source="test"
    )
    assessment = Assessment.objects.create(
        course_offering=offering,
        title="Essay Exam",
        total_points=Decimal("20"),
        passing_score_pct=Decimal("50"),
        max_attempts=1,
        status="published",
        created_by=instructor,
        anonymous_grading="blind",
    )
    question = Question.objects.create(
        title="Load factor",
        question_type="essay",
        difficulty="intermediate",
        owner=instructor,
        status="published",
    )
    version = QuestionVersion.objects.create(
        question=question,
        version_number=1,
        points=Decimal("20"),
        content={"prompt": "Explain load factor."},
    )
    now = timezone.now()
    attempt = AssessmentAttempt.objects.create(
        assessment=assessment,
        student=student,
        attempt_number=1,
        status="submitted",
        started_at=now - datetime.timedelta(hours=2),
        deadline_at=now,
        submitted_at=now,
    )
    AttemptSnapshot.objects.create(
        attempt=attempt,
        assessment_data={"title": assessment.title},
        randomization_seed=uuid.uuid4().hex,
    )
    answer = AttemptAnswer.objects.create(
        attempt=attempt,
        question_version=version,
        section_order=0,
        question_order=0,
        answer_data={"text": "Loading increases stall speed."},
        status="submitted",
    )
    return ManualMarking.objects.create(
        attempt_answer=answer,
        marker=instructor,
        score=Decimal("12.00"),
        max_score=Decimal("20.00"),
        is_blind=True,
    )


class TestModerationAudit:
    def test_override_writes_an_audit_event(self, marking, moderator):
        from communications.models import AuditEvent

        before = AuditEvent.objects.filter(action="grade.changed").count()
        response = _client(moderator).post(
            "/api/moderation-actions/",
            {
                "manual_marking": marking.id,
                "action": "override",
                "score_after": "16.00",
                "reason": "Second read: rubric criterion 2 was under-scored.",
            },
            format="json",
        )
        assert response.status_code == 201, response.data

        events = AuditEvent.objects.filter(action="grade.changed")
        assert events.count() == before + 1
        event = events.order_by("-id").first()
        assert event.target_id == str(marking.id)
        metadata = event.metadata or {}
        # The audited facts: whose mark moved, and that it was blind.
        assert metadata["student_id"] == marking.attempt_answer.attempt.student_id
        assert metadata["was_blind"] is True
        assert metadata["marker_id"] == marking.marker_id

    def test_return_for_remark_is_also_audited(self, marking, moderator):
        from communications.models import AuditEvent

        response = _client(moderator).post(
            "/api/moderation-actions/",
            {
                "manual_marking": marking.id,
                "action": "return",
                "reason": "Marker used the wrong rubric version.",
            },
            format="json",
        )
        assert response.status_code == 201, response.data
        marking.refresh_from_db()
        assert marking.score is None
        assert AuditEvent.objects.filter(
            action="grade.changed",
            target_id=str(marking.id),
        ).exists()

    def test_audit_failure_does_not_undo_the_edit(self, marking, moderator, monkeypatch):
        """A trail write that fails leaves the correction standing."""
        from assessment.api import scoring_views

        def _boom(*args, **kwargs):
            raise RuntimeError("audit backend down")

        monkeypatch.setattr(scoring_views.AuditLogger, "log", _boom)
        response = _client(moderator).post(
            "/api/moderation-actions/",
            {
                "manual_marking": marking.id,
                "action": "override",
                "score_after": "18.00",
            },
            format="json",
        )
        assert response.status_code == 201, response.data
        marking.refresh_from_db()
        assert marking.score == Decimal("18.00")

    def test_blind_marking_hides_the_name_in_the_list(self, marking, moderator):
        response = _client(moderator).get("/api/manual-markings/")
        assert response.status_code == 200, response.data
        rows = response.data["results"] if isinstance(response.data, dict) else response.data
        assert rows, "expected the marking to be listed"
        assert all(
            row["student_name"] == "(blind marking)" for row in rows if row["id"] == marking.id
        )
