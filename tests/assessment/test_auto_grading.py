"""
Sprint 27 — the scoring engine (Blackboard mapping: "Score = sum of
questions' auto scoring", claimed ✅ in the mapping but never built).

What these tests pin:

1. **Objective answers score themselves** — mcq, multi-select (with and
   without partial credit), true/false, fill-blank (normalised), and the
   three new aviation types, each against the immutable attempt snapshot.
2. **Manual types stay manual** — an essay with no marker leaves the
   attempt totals null; the grader never invents a score a human should
   give.
3. **Regrade is idempotent** — a fixed key overwrites the previous
   numbers instead of stacking on them.
4. **Submit reports honestly** — the grading report rides the response,
   and the snapshot ships *without* the answers (the redaction).
5. **Question analysis** — difficulty and discrimination over graded
   attempts, staff-only.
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
    return _user("aginstr", "instructor")


@pytest.fixture
def student(db):
    return _user("agstudent", "student")


@pytest.fixture
def paper(db, instructor, student):
    """
    One assessment, six questions:

    | # | type                     | pts | key                      |
    |---|--------------------------|-----|--------------------------|
    | 1 | mcq_single               | 5   | selected_option_id "b"   |
    | 2 | mcq_multi (proportional) | 4   | ["a","b"]                |
    | 3 | true_false               | 2   | answer true              |
    | 4 | fill_blank               | 3   | blank 0 ∈ {paris}        |
    | 5 | flight_scenario          | 6   | selected_option_id "c"   |
    | 6 | essay                    | 10  | (none — human marks it)  |

    Plus the attempt snapshot exactly as the start view builds it, so the
    grader reads the same paper the student was shown.
    """
    from academic.models.course import Course, CourseOffering
    from academic.models.enrollment import Enrollment
    from academic.models.institution import AcademicSession, Institution, Term
    from assessment.models import (
        Assessment,
        AssessmentAttempt,
        AssessmentSection,
        AssessmentSectionQuestion,
        AttemptAnswer,
        ObjectiveAnswerKey,
        Question,
        QuestionVersion,
    )

    suffix = uuid.uuid4().hex[:6]
    institution = Institution.objects.create(name=f"AG Inst {suffix}", short_name=f"AG{suffix}")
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
        code=f"AG{suffix}",
        start_date=datetime.date(2026, 9, 1),
        end_date=datetime.date(2026, 12, 20),
        registration_open=datetime.date(2026, 8, 1),
        registration_close=datetime.date(2026, 9, 15),
        add_deadline=datetime.date(2027, 9, 10),
        drop_deadline=datetime.date(2027, 9, 20),
        grade_submission_deadline=datetime.date(2027, 12, 20),
    )
    course = Course.objects.create(
        code=f"AG{suffix}", title="Grading 101", institution=institution, credits=3
    )
    offering = CourseOffering.objects.create(
        course=course, term=term, section="01", instructor=instructor, status="open", capacity=30
    )
    Enrollment.objects.create(
        student=student, course_offering=offering, status="active", enrollment_source="test"
    )

    assessment = Assessment.objects.create(
        course_offering=offering,
        title="Knowledge Check",
        total_points=Decimal("30.00"),
        passing_score_pct=Decimal("50.00"),
        time_limit_minutes=60,
        max_attempts=3,
        show_results_after=True,
        status="published",
        created_by=instructor,
        assignment_type="knowledge",
    )
    section = AssessmentSection.objects.create(assessment=assessment, title="Part 1")

    def add(qtype, points, content, key=None, key_rules=None, order=0):
        question = Question.objects.create(
            title=f"q-{qtype}-{order}",
            question_type=qtype,
            difficulty="intermediate",
            owner=instructor,
            status="published",
        )
        version = QuestionVersion.objects.create(
            question=question, version_number=1, points=Decimal(str(points)), content=content
        )
        AssessmentSectionQuestion.objects.create(
            section=section, question_version=version, order=order
        )
        if key is not None:
            ObjectiveAnswerKey.objects.create(
                question_version=version, correct_answer=key, partial_credit_rules=key_rules or {}
            )
        return version

    v_mcq = add(
        "mcq_single",
        5,
        {
            "stem": "Minimum fuel at Takeoff?",
            "options": [
                {"id": "a", "text": "0 kg", "is_correct": False},
                {"id": "b", "text": "DGZMC", "is_correct": True},
                {"id": "c", "text": "50 kg", "is_correct": False},
            ],
        },
        key={"selected_option_id": "b"},
        order=0,
    )
    v_multi = add(
        "mcq_multi",
        4,
        {
            "stem": "Which are required documents?",
            "options": [
                {"id": "a", "text": "ARROW", "is_correct": True},
                {"id": "b", "text": "MEL", "is_correct": True},
                {"id": "c", "text": "COB", "is_correct": False},
            ],
        },
        key={"selected_option_ids": ["a", "b"]},
        key_rules={"multi_select": "proportional"},
        order=1,
    )
    v_tf = add(
        "true_false",
        2,
        {"stem": "A mayday call uses 121.5.", "options": []},
        key={"answer": True},
        order=2,
    )
    v_blank = add(
        "fill_blank",
        3,
        {
            "stem_with_blanks": "The capital of France is {{0}}.",
            "acceptable_answers": [{"text": "Paris"}],
        },
        key={"answers": [{"blank_index": 0, "text": "Paris"}]},
        order=3,
    )
    v_scenario = add(
        "flight_scenario",
        6,
        {
            "stem": "Engine failure after takeoff at 200ft. Best action?",
            "options": [
                {"id": "a", "text": "Turn back", "is_correct": False},
                {"id": "b", "text": "Land ahead", "is_correct": False},
                {
                    "id": "c",
                    "text": "Best glide, land ahead",
                    "is_correct": True,
                    "regulation_ref": "CS-25.121",
                },
            ],
        },
        key={"selected_option_id": "c"},
        order=4,
    )
    v_essay = add("essay", 10, {"prompt": "Explain load factor."}, key=None, order=5)

    def build_attempt(answers, *, number=1):
        """Attempt + snapshot + answers, mirroring the start view."""
        questions = []
        versions = [v_mcq, v_multi, v_tf, v_blank, v_scenario, v_essay]
        for order, version in enumerate(versions):
            questions.append(
                {
                    "id": version.id,
                    "stem": version.content.get("stem")
                    or version.content.get("prompt")
                    or version.content.get("stem_with_blanks", ""),
                    "options": version.content.get("options", []),
                    "question_type": version.question.question_type,
                    "points": str(version.points),
                }
            )
        now = timezone.now()
        attempt = AssessmentAttempt.objects.create(
            assessment=assessment,
            student=student,
            attempt_number=number,
            status="submitted",
            started_at=now - datetime.timedelta(hours=1),
            deadline_at=now + datetime.timedelta(minutes=30),
            submitted_at=now,
        )
        from assessment.models import AttemptSnapshot

        AttemptSnapshot.objects.create(
            attempt=attempt,
            assessment_data={
                "title": assessment.title,
                "sections": [
                    {
                        "title": section.title,
                        "instructions": "",
                        "page_breaks": 0,
                        "questions": questions,
                    }
                ],
            },
            randomization_seed=uuid.uuid4().hex,
        )
        for order, (version, data, status) in enumerate(answers):
            AttemptAnswer.objects.create(
                attempt=attempt,
                question_version=version,
                section_order=0,
                question_order=order,
                answer_data=data,
                status=status,
            )
        return attempt

    return {
        "assessment": assessment,
        "section": section,
        "student": student,
        "instructor": instructor,
        "offering": offering,
        "mcq": v_mcq,
        "multi": v_multi,
        "tf": v_tf,
        "blank": v_blank,
        "scenario": v_scenario,
        "essay": v_essay,
        "versions": [v_mcq, v_multi, v_tf, v_blank, v_scenario, v_essay],
        "build_attempt": build_attempt,
    }


ALL_RIGHT = [
    (None, {"selected_option_id": "b"}, "submitted"),
    (None, {"selected_option_ids": ["a", "b"]}, "submitted"),
    (None, {"answer": True}, "submitted"),
    (None, {"answers": [{"blank_index": 0, "text": " Paris. "}]}, "submitted"),
    (None, {"selected_option_id": "c"}, "submitted"),
    (None, {"text": "Lift = weight in a turn."}, "submitted"),
]


def _answers_for(paper, spec):
    """Bind spec entries (version=None → positional) to the paper's versions."""
    return [
        (version, data, status)
        for version, (_, data, status) in zip(paper["versions"], spec, strict=False)
    ]


# ── 1. The engine ────────────────────────────────────────────────────────────


class TestGradeAttempt:
    def test_every_objective_type_scores(self, paper):
        from assessment.services.auto_grader import grade_attempt

        attempt = paper["build_attempt"](_answers_for(paper, ALL_RIGHT))
        report = grade_attempt(attempt)

        assert report["graded"] == 5
        assert report["pending_manual"] == 1  # the essay
        assert report["total_score"] is None  # essay unmarked → no totals

        scores = {a.question_version_id: a for a in attempt.answers.all()}
        assert scores[paper["mcq"].id].score == Decimal("5.00")
        assert scores[paper["mcq"].id].is_correct is True
        assert scores[paper["multi"].id].score == Decimal("4.00")
        assert scores[paper["tf"].id].score == Decimal("2.00")
        assert scores[paper["blank"].id].score == Decimal("3.00")
        assert scores[paper["scenario"].id].score == Decimal("6.00")
        assert scores[paper["scenario"].id].is_correct is True
        # The essay gets nothing invented.
        assert scores[paper["essay"].id].score is None
        assert scores[paper["essay"].id].is_correct is None

    def test_wrong_answers_score_zero(self, paper):
        from assessment.services.auto_grader import grade_attempt

        spec = [
            (None, {"selected_option_id": "a"}, "submitted"),
            (None, {"selected_option_ids": ["c"]}, "submitted"),
            (None, {"answer": False}, "submitted"),
            (None, {"answers": [{"blank_index": 0, "text": "Lyon"}]}, "submitted"),
            (None, {"selected_option_id": "a"}, "submitted"),
            (None, {"text": "something"}, "submitted"),
        ]
        attempt = paper["build_attempt"](_answers_for(paper, spec))
        grade_attempt(attempt)
        scores = {a.question_version_id: a for a in attempt.answers.all()}
        assert scores[paper["mcq"].id].score == Decimal("0.00")
        assert scores[paper["mcq"].id].is_correct is False
        assert scores[paper["blank"].id].is_correct is False
        assert scores[paper["essay"].id].score is None

    def test_multi_select_partial_credit(self, paper):
        from assessment.services.auto_grader import grade_attempt

        # One of two correct, nothing wrong → half of 4 points.
        spec = list(ALL_RIGHT)
        spec[1] = (None, {"selected_option_ids": ["a"]}, "submitted")
        attempt = paper["build_attempt"](_answers_for(paper, spec), number=1)
        grade_attempt(attempt)
        answer = attempt.answers.get(question_version=paper["multi"])
        assert answer.score == Decimal("2.00")
        assert answer.is_correct is False

        # One right + one wrong → proportional floor of zero.
        spec[1] = (None, {"selected_option_ids": ["a", "c"]}, "submitted")
        attempt2 = paper["build_attempt"](_answers_for(paper, spec), number=2)
        grade_attempt(attempt2)
        assert attempt2.answers.get(question_version=paper["multi"]).score == Decimal("0.00")

    def test_totals_and_pass_when_everything_scored(self, paper):
        from assessment.models import ManualMarking
        from assessment.services.auto_grader import grade_attempt

        attempt = paper["build_attempt"](_answers_for(paper, ALL_RIGHT))
        ManualMarking.objects.create(
            attempt_answer=attempt.answers.get(question_version=paper["essay"]),
            marker=paper["instructor"],
            score=Decimal("8.00"),
            max_score=Decimal("10.00"),
        )
        report = grade_attempt(attempt)

        # 5+4+2+3+6 objective + 8 marked essay = 28 of 30.
        assert report["total_score"] == "28.00"
        assert report["percentage"] == "93.33"
        assert report["passed"] is True
        attempt.refresh_from_db()
        assert attempt.percentage == Decimal("93.33")

    def test_unanswered_objective_scores_zero_in_totals(self, paper):
        from assessment.models import ManualMarking
        from assessment.services.auto_grader import grade_attempt

        spec = [(None, {}, "unanswered") for _ in range(5)]
        spec.append((None, {"text": "essay"}, "submitted"))
        attempt = paper["build_attempt"](_answers_for(paper, spec))
        ManualMarking.objects.create(
            attempt_answer=attempt.answers.get(question_version=paper["essay"]),
            marker=paper["instructor"],
            score=Decimal("10.00"),
            max_score=Decimal("10.00"),
        )
        report = grade_attempt(attempt)

        assert report["unanswered"] == 5
        assert report["total_score"] == "10.00"  # the marked essay only
        assert report["passed"] is False  # 10/30 < 50%

    def test_question_without_key_defers_to_a_human(self, paper):
        from assessment.models import ObjectiveAnswerKey
        from assessment.services.auto_grader import grade_attempt

        ObjectiveAnswerKey.objects.filter(question_version=paper["mcq"]).delete()
        attempt = paper["build_attempt"](_answers_for(paper, ALL_RIGHT))
        report = grade_attempt(attempt)

        assert report["pending_manual"] == 2  # essay + keyless mcq
        assert report["total_score"] is None
        answer = attempt.answers.get(question_version=paper["mcq"])
        assert answer.score is None

    def test_regrade_overwrites_instead_of_stacking(self, paper):
        from assessment.models import (
            ManualMarking,
            ObjectiveAnswerKey,
        )
        from assessment.services.auto_grader import grade_attempt

        attempt = paper["build_attempt"](_answers_for(paper, ALL_RIGHT))
        # Mark the essay so the attempt has totals to compare.
        ManualMarking.objects.create(
            attempt_answer=attempt.answers.get(question_version=paper["essay"]),
            marker=paper["instructor"],
            score=Decimal("10.00"),
            max_score=Decimal("10.00"),
        )
        grade_attempt(attempt)
        first = attempt.answers.get(question_version=paper["mcq"]).score
        assert first == Decimal("5.00")
        attempt.refresh_from_db()
        assert attempt.total_score == Decimal("30.00")

        # The key was wrong: flip it and regrade. The previous run must
        # be replaced, not added to.
        ObjectiveAnswerKey.objects.filter(question_version=paper["mcq"]).update(
            correct_answer={"selected_option_id": "a"}
        )
        report = grade_attempt(attempt)
        answer = attempt.answers.get(question_version=paper["mcq"])
        assert answer.score == Decimal("0.00")
        assert answer.is_correct is False
        assert report["total_score"] == "25.00"  # 30 − 5, not 30 + 15

    def test_keyless_regrade_leaves_totals_null(self, paper):
        """Without the essay marked, totals stay honestly null even when
        every objective answer has a score."""
        from assessment.models import ObjectiveAnswerKey
        from assessment.services.auto_grader import grade_attempt

        attempt = paper["build_attempt"](_answers_for(paper, ALL_RIGHT))
        grade_attempt(attempt)
        ObjectiveAnswerKey.objects.filter(question_version=paper["mcq"]).update(
            correct_answer={"selected_option_id": "a"}
        )
        report = grade_attempt(attempt)
        assert report["total_score"] is None
        assert report["pending_manual"] == 1


# ── 2. The submit path + the snapshot redaction ──────────────────────────────


class TestSubmitAndRedaction:
    @pytest.fixture
    def in_progress(self, paper):
        attempt = paper["build_attempt"](_answers_for(paper, ALL_RIGHT))
        attempt.status = "in_progress"
        attempt.idempotency_key = None
        attempt.total_score = None
        attempt.percentage = None
        attempt.passed = None
        attempt.save(
            update_fields=["status", "idempotency_key", "total_score", "percentage", "passed"]
        )
        from assessment.models import AttemptAnswer

        AttemptAnswer.objects.filter(attempt=attempt).update(score=None)
        return attempt

    def test_submit_runs_the_grader_and_reports_honestly(self, paper, in_progress):
        response = _client(paper["student"]).post(
            f"/api/attempts/{in_progress.id}/submit/", {"idempotency_key": "abc-123"}, format="json"
        )
        assert response.status_code == 200, response.data
        grading = response.data["grading"]
        assert grading["graded"] == 5
        assert grading["pending_manual"] == 1
        # Essay unmarked → totals honestly null, not a zero.
        assert response.data["total_score"] is None
        assert response.data["percentage"] is None

    def test_submit_is_idempotent(self, paper, in_progress):
        first = _client(paper["student"]).post(
            f"/api/attempts/{in_progress.id}/submit/", {"idempotency_key": "abc-123"}, format="json"
        )
        second = _client(paper["student"]).post(
            f"/api/attempts/{in_progress.id}/submit/", {"idempotency_key": "abc-123"}, format="json"
        )
        assert first.status_code == 200
        assert second.status_code == 200

    def test_snapshot_never_ships_the_answers(self, paper, in_progress):
        """The start/submitted payload carries the paper minus is_correct —
        the leak the answer-leakage suite never covered for snapshots."""
        response = _client(paper["student"]).post(
            f"/api/attempts/{in_progress.id}/submit/",
            {"idempotency_key": "leak-check"},
            format="json",
        )
        assert response.status_code == 200

        def walk(node):
            if isinstance(node, dict):
                for key, value in node.items():
                    assert key not in {"is_correct", "correct_answer"}, key
                    walk(value)
            elif isinstance(node, list):
                for child in node:
                    walk(child)

        snapshot = response.data["snapshot"]
        assert snapshot is not None
        walk(snapshot["assessment_data"])
        # …while the paper itself is still readable.
        questions = snapshot["assessment_data"]["sections"][0]["questions"]
        assert len(questions) == 6
        assert questions[0]["options"][1]["text"] == "DGZMC"

    def test_regrade_needs_the_grade_permission(self, paper, in_progress, student):
        from assessment.models import ManualMarking

        ManualMarking.objects.create(
            attempt_answer=in_progress.answers.get(question_version=paper["essay"]),
            marker=paper["instructor"],
            score=Decimal("8.00"),
            max_score=Decimal("10.00"),
        )
        assert (
            _client(student)
            .post(
                f"/api/attempts/{in_progress.id}/regrade/",
            )
            .status_code
            == 403
        )

        response = _client(paper["instructor"]).post(f"/api/attempts/{in_progress.id}/regrade/")
        assert response.status_code == 200, response.data
        assert response.data["total_score"] == "28.00"  # 20 objective + 8


# ── 3. Question analysis ─────────────────────────────────────────────────────


class TestQuestionAnalysis:
    @pytest.fixture
    def graded_cohort(self, paper):
        """Five attempts: everyone right on q1, and scores falling off
        along the paper so discrimination has something to measure."""
        from assessment.models import ManualMarking
        from assessment.services.auto_grader import grade_attempt

        attempts = []
        variants = [
            ALL_RIGHT,
            [
                (None, {"selected_option_id": "b"}, "submitted"),
                (None, {"selected_option_ids": ["a", "b"]}, "submitted"),
                (None, {"answer": True}, "submitted"),
                (None, {"answers": [{"blank_index": 0, "text": "paris"}]}, "submitted"),
                (None, {"selected_option_id": "a"}, "submitted"),
                (None, {"text": "weak"}, "submitted"),
            ],
            [
                (None, {"selected_option_id": "b"}, "submitted"),
                (None, {"selected_option_ids": ["a"]}, "submitted"),
                (None, {"answer": False}, "submitted"),
                (None, {"answers": [{"blank_index": 0, "text": "lyon"}]}, "submitted"),
                (None, {"selected_option_id": "a"}, "submitted"),
                (None, {"text": "weak"}, "submitted"),
            ],
            [
                (None, {"selected_option_id": "b"}, "submitted"),
                (None, {"selected_option_ids": ["c"]}, "submitted"),
                (None, {"answer": False}, "submitted"),
                (None, {"answers": [{"blank_index": 0, "text": "lyon"}]}, "submitted"),
                (None, {"selected_option_id": "a"}, "submitted"),
                (None, {"text": "weak"}, "submitted"),
            ],
            [
                (None, {"selected_option_id": "b"}, "submitted"),
                (None, {"selected_option_ids": ["c"]}, "submitted"),
                (None, {"answer": False}, "submitted"),
                (None, {"answers": [{"blank_index": 0, "text": "lyon"}]}, "submitted"),
                (None, {"selected_option_id": "a"}, "submitted"),
                (None, {"text": "weak"}, "submitted"),
            ],
        ]
        for number, spec in enumerate(variants, start=1):
            attempt = paper["build_attempt"](_answers_for(paper, spec), number=number)
            # Mark the essays so totals exist for every attempt.
            ManualMarking.objects.create(
                attempt_answer=attempt.answers.get(question_version=paper["essay"]),
                marker=paper["instructor"],
                score=Decimal("5.00"),
                max_score=Decimal("10.00"),
            )
            grade_attempt(attempt)
            attempts.append(attempt)
        return attempts

    def test_difficulty_and_discrimination(self, paper, graded_cohort):
        response = _client(paper["instructor"]).get(
            f"/api/assessments/{paper['assessment'].id}/question-analysis/"
        )
        assert response.status_code == 200, response.data
        body = response.data
        assert body["status"] == "completed"
        assert body["graded_attempts"] == 5

        rows = {q["question_id"]: q for q in body["questions"]}
        mcq_row = rows[paper["mcq"].id]
        assert mcq_row["difficulty_pct"] == 100.0
        assert mcq_row["difficulty"] == "easy"
        assert mcq_row["attempts"] == 5

        scenario_row = rows[paper["scenario"].id]
        assert scenario_row["difficulty_pct"] == 20.0
        assert scenario_row["difficulty"] == "hard"
        # One correct among five with a spread of totals: the label is
        # computed, and it is one of the four known values.
        assert scenario_row["discrimination_label"] in {"good", "fair", "poor", "not_enough_data"}

    def test_students_cannot_read_the_statistics(self, paper, graded_cohort, student):
        response = _client(student).get(
            f"/api/assessments/{paper['assessment'].id}/question-analysis/"
        )
        assert response.status_code == 403


# ── 4. The new types and the assignment_type field ───────────────────────────


class TestAviationQuestionTypes:
    @pytest.mark.parametrize(
        "qtype",
        [
            "flight_scenario",
            "simulator_scenario",
            "regulatory_interpretation",
        ],
    )
    def test_type_is_registered_and_fits_the_column(self, db, instructor, qtype):
        from assessment.models import Question

        question = Question.objects.create(
            title=f"type-{qtype}", question_type=qtype, difficulty="intermediate", owner=instructor
        )
        question.refresh_from_db()
        assert question.question_type == qtype

    @pytest.mark.parametrize(
        "qtype",
        [
            "flight_scenario",
            "simulator_scenario",
            "regulatory_interpretation",
        ],
    )
    def test_scenarios_auto_grade_as_single_select(self, qtype):
        from assessment.services.auto_grader import score_answer

        key = {"selected_option_id": "b"}
        right = score_answer(qtype, {"selected_option_id": "b"}, key)
        wrong = score_answer(qtype, {"selected_option_id": "a"}, key)
        assert right == (Decimal(1), True)
        assert wrong == (Decimal(0), False)

    def test_essay_is_never_auto_graded(self):
        from assessment.services.auto_grader import score_answer

        assert score_answer("essay", {"text": "x"}, None) is None

    def test_assignment_type_roundtrips_through_the_api(self, paper, instructor):
        client = _client(instructor)
        response = client.post(
            "/api/assessments/",
            {
                "course_offering": paper["offering"].id,
                "title": "Flight check",
                "assignment_type": "flight_training",
                "passing_score_pct": "70.00",
            },
            format="json",
        )
        assert response.status_code == 201, response.data
        assert response.data["assignment_type"] == "flight_training"

        bad = client.post(
            "/api/assessments/",
            {
                "course_offering": paper["offering"].id,
                "title": "Nope",
                "assignment_type": "telepathy",
            },
            format="json",
        )
        assert bad.status_code == 400

        assert paper["assessment"].assignment_type == "knowledge"
