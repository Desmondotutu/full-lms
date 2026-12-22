"""
P0c — question analysis response distribution.

The endpoint already reported difficulty/discrimination per question;
the frontend panel also needs *which options students chose*. That is
counted from the stored answers against the frozen snapshot options,
with the correct option identified from the ObjectiveAnswerKey (real
snapshots are sanitized and carry no ``is_correct`` flag — the fixture
below mirrors that). Types whose answers do not name options report
``response_distribution: None``, never an invented breakdown.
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
        password="test-password-123",
        role=role, is_active=True,
    )


def _client(user):
    client = APIClient(SERVER_NAME=TEST_DOMAIN)
    client.force_authenticate(user)
    return client


@pytest.fixture
def paper(db):
    """Four objective questions; snapshot options sanitized (id/text
    only), exactly as build_snapshot_data freezes them."""
    from academic.models.course import Course, CourseOffering
    from academic.models.enrollment import Enrollment
    from academic.models.institution import AcademicSession, Institution, Term
    from assessment.models import (
        Assessment,
        AssessmentAttempt,
        AssessmentSection,
        AssessmentSectionQuestion,
        AttemptAnswer,
        AttemptSnapshot,
        ObjectiveAnswerKey,
        Question,
        QuestionVersion,
    )

    instructor = _user("qainstr", "instructor")
    student = _user("qastudent", "student")
    suffix = uuid.uuid4().hex[:6]
    institution = Institution.objects.create(
        name=f"QA Inst {suffix}", short_name=f"QA{suffix}")
    session = AcademicSession.objects.create(
        institution=institution, name="2026",
        start_date=datetime.date(2026, 1, 1),
        end_date=datetime.date(2026, 12, 31), is_current=True)
    term = Term.objects.create(
        session=session, name="Fall 2026", code=f"QA{suffix}",
        start_date=datetime.date(2026, 9, 1),
        end_date=datetime.date(2026, 12, 20),
        registration_open=datetime.date(2026, 8, 1),
        registration_close=datetime.date(2026, 9, 15),
        add_deadline=datetime.date(2027, 9, 10),
        drop_deadline=datetime.date(2027, 9, 20),
        grade_submission_deadline=datetime.date(2027, 12, 20))
    course = Course.objects.create(
        code=f"QA{suffix}", title="Analysis 101",
        institution=institution, credits=3)
    offering = CourseOffering.objects.create(
        course=course, term=term, section="01", instructor=instructor,
        status="open", capacity=30)
    Enrollment.objects.create(
        student=student, course_offering=offering, status="active",
        enrollment_source="test")
    assessment = Assessment.objects.create(
        course_offering=offering, title="Knowledge Check",
        total_points=Decimal("14.00"), passing_score_pct=Decimal("50.00"),
        time_limit_minutes=60, max_attempts=10,
        show_results_after=True, status="published",
        created_by=instructor, assignment_type="knowledge")
    section = AssessmentSection.objects.create(
        assessment=assessment, title="Part 1")

    def add(qtype, points, content, key, order):
        question = Question.objects.create(
            title=f"q-{qtype}-{order}", question_type=qtype,
            difficulty="intermediate", owner=instructor, status="published")
        version = QuestionVersion.objects.create(
            question=question, version_number=1,
            points=Decimal(str(points)), content=content)
        AssessmentSectionQuestion.objects.create(
            section=section, question_version=version, order=order)
        ObjectiveAnswerKey.objects.create(
            question_version=version, correct_answer=key,
            partial_credit_rules=(
                {"multi_select": "proportional"}
                if qtype == "mcq_multi" else {}))
        return version

    versions = [
        add("mcq_single", 5, {
            "stem": "Minimum fuel at takeoff?",
            "options": [
                {"id": "a", "text": "0 kg"},
                {"id": "b", "text": "DGZMC"},
                {"id": "c", "text": "50 kg"},
            ]}, {"selected_option_id": "b"}, 0),
        add("mcq_multi", 4, {
            "stem": "Which are required documents?",
            "options": [
                {"id": "a", "text": "ARROW"},
                {"id": "b", "text": "MEL"},
                {"id": "c", "text": "COB"},
            ]}, {"selected_option_ids": ["a", "b"]}, 1),
        add("true_false", 2, {
            "stem": "A mayday call uses 121.5.", "options": [],
        }, {"answer": True}, 2),
        add("fill_blank", 3, {
            "stem_with_blanks": "The capital of France is {{0}}.",
        }, {"answers": [{"blank_index": 0, "text": "Paris"}]}, 3),
    ]

    def build_attempt(answers, *, number):
        """answers: list of (answer_data, status), positional."""
        questions = [{
            "id": version.id,
            "stem": version.content.get("stem")
            or version.content.get("stem_with_blanks", ""),
            "options": version.content.get("options", []),
            "question_type": version.question.question_type,
            "points": str(version.points),
        } for version in versions]
        now = timezone.now()
        attempt = AssessmentAttempt.objects.create(
            assessment=assessment, student=student, attempt_number=number,
            status="submitted",
            started_at=now - datetime.timedelta(hours=1),
            deadline_at=now + datetime.timedelta(minutes=30),
            submitted_at=now)
        AttemptSnapshot.objects.create(
            attempt=attempt,
            assessment_data={
                "title": assessment.title,
                "sections": [{
                    "title": section.title, "instructions": "",
                    "page_breaks": 0, "questions": questions,
                }],
            },
            randomization_seed=uuid.uuid4().hex)
        for order, (version, (data, status)) in enumerate(
                zip(versions, answers)):
            AttemptAnswer.objects.create(
                attempt=attempt, question_version=version,
                section_order=0, question_order=order,
                answer_data=data, status=status)
        return attempt

    return {
        "assessment": assessment, "instructor": instructor,
        "student": student, "versions": versions,
        "build_attempt": build_attempt,
    }


# Five graded attempts; attempt 5 leaves the MCQ blank.
COHORT = [
    [({"selected_option_id": "b"}, "submitted"),
     ({"selected_option_ids": ["a", "b"]}, "submitted"),
     ({"answer": True}, "submitted"),
     ({"answers": [{"blank_index": 0, "text": "paris"}]}, "submitted")],
    [({"selected_option_id": "b"}, "submitted"),
     ({"selected_option_ids": ["a"]}, "submitted"),
     ({"answer": True}, "submitted"),
     ({"answers": [{"blank_index": 0, "text": "paris"}]}, "submitted")],
    [({"selected_option_id": "a"}, "submitted"),
     ({"selected_option_ids": ["a", "c"]}, "submitted"),
     ({"answer": False}, "submitted"),
     ({"answers": [{"blank_index": 0, "text": "lyon"}]}, "submitted")],
    [({"selected_option_id": "c"}, "submitted"),
     ({"selected_option_ids": ["c"]}, "submitted"),
     ({"answer": False}, "submitted"),
     ({"answers": [{"blank_index": 0, "text": "lyon"}]}, "submitted")],
    [({}, "unanswered"),
     ({"selected_option_ids": ["a", "b"]}, "submitted"),
     ({"answer": True}, "submitted"),
     ({"answers": [{"blank_index": 0, "text": "paris"}]}, "submitted")],
]


@pytest.fixture
def analysis(paper):
    from assessment.services.auto_grader import grade_attempt

    for number, spec in enumerate(COHORT, start=1):
        grade_attempt(paper["build_attempt"](spec, number=number))
    response = _client(paper["instructor"]).get(
        f"/api/assessments/{paper['assessment'].id}/question-analysis/")
    assert response.status_code == 200, response.data
    return response.data


def _row(body, paper, index):
    rows = {q["question_id"]: q for q in body["questions"]}
    return rows[paper["versions"][index].id]


def _by_option(row):
    return {o["option_id"]: o for o in row["response_distribution"]}


class TestResponseDistribution:
    def test_existing_keys_unchanged(self, paper, analysis):
        assert analysis["assessment_id"] == paper["assessment"].id
        assert analysis["graded_attempts"] == 5
        assert analysis["status"] == "completed"
        mcq = _row(analysis, paper, 0)
        assert mcq["question_type"] == "mcq_single"
        assert mcq["stem"] == "Minimum fuel at takeoff?"
        assert mcq["attempts"] == 5
        assert mcq["difficulty_pct"] == 40.0
        assert mcq["difficulty"] == "medium"
        assert "discrimination" in mcq
        assert "discrimination_label" in mcq

    def test_single_select_counts_pct_and_correct_flag(self, paper, analysis):
        mcq = _row(analysis, paper, 0)
        options = _by_option(mcq)
        assert [o["option_id"] for o in mcq["response_distribution"]] == [
            "a", "b", "c"]
        assert options["a"] == {
            "option_id": "a", "text": "0 kg", "count": 1,
            "pct": 20.0, "is_correct": False}
        assert options["b"]["count"] == 2
        assert options["b"]["pct"] == 40.0
        assert options["b"]["is_correct"] is True
        assert options["c"]["count"] == 1
        assert mcq["unanswered"] == 1

    def test_multi_select_counts_each_selection(self, paper, analysis):
        multi = _row(analysis, paper, 1)
        options = _by_option(multi)
        assert options["a"]["count"] == 4
        assert options["a"]["pct"] == 80.0
        assert options["a"]["is_correct"] is True
        assert options["b"]["count"] == 2
        assert options["b"]["is_correct"] is True
        assert options["c"]["count"] == 2
        assert options["c"]["is_correct"] is False
        assert multi["unanswered"] == 0

    def test_true_false_synthesizes_options(self, paper, analysis):
        tf = _row(analysis, paper, 2)
        options = _by_option(tf)
        assert options["true"] == {
            "option_id": "true", "text": "True", "count": 3,
            "pct": 60.0, "is_correct": True}
        assert options["false"]["count"] == 2
        assert options["false"]["is_correct"] is False
        assert tf["unanswered"] == 0

    def test_non_option_type_reports_null_distribution(self, paper, analysis):
        blank = _row(analysis, paper, 3)
        assert blank["response_distribution"] is None
        assert blank["unanswered"] == 0

    def test_student_cannot_read_distribution(self, paper, analysis):
        response = _client(paper["student"]).get(
            f"/api/assessments/{paper['assessment'].id}/question-analysis/")
        assert response.status_code == 403

    def test_no_attempts_is_an_honest_empty(self, paper):
        response = _client(paper["instructor"]).get(
            f"/api/assessments/{paper['assessment'].id}/question-analysis/")
        assert response.status_code == 200, response.data
        assert response.data["graded_attempts"] == 0
        assert response.data["questions"] == []
        assert response.data["status"] == "not_enough_data"
