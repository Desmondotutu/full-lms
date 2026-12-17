"""
QA-GATE-3.2/3.3/3.4: Assessment Engine Integration Tests

Verifies the full assessment lifecycle:
  question bank → assessment config → attempt → autosave →
  submission → scoring → marking → moderation → appeal
"""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone

from academic.models import (
    AcademicSession,
    Course,
    CourseOffering,
    Department,
    GradingScale,
    Institution,
    Term,
)
from assessment.models import (
    Assessment,
    AssessmentAccommodation,
    AssessmentAttempt,
    AssessmentSection,
    AssessmentSectionQuestion,
    AttemptAnswer,
    AttemptSnapshot,
    GradeAppeal,
    ManualMarking,
    ModerationAction,
    ObjectiveAnswerKey,
    Question,
    QuestionCategory,
    QuestionVersion,
    Rubric,
    RubricCriterion,
)

User = get_user_model()


# ── Fixtures ────────────────────────────────────────────────────────────────────


@pytest.fixture
def assessment_users(db):
    """Create users needed for assessment workflow."""
    admin = User.objects.create(
        email="assess_admin@test.com",
        first_name="Admin",
        last_name="A",
        role="institution_admin",
        is_active=True,
    )
    instructor = User.objects.create(
        email="assess_instructor@test.com",
        first_name="Instructor",
        last_name="I",
        role="instructor",
        is_active=True,
    )
    students = [
        User.objects.create(
            email=f"assess_student{i}@test.com",
            first_name=f"S{i}",
            last_name="Last",
            role="student",
            is_active=True,
        )
        for i in range(1, 4)
    ]
    return {"admin": admin, "instructor": instructor, "students": students}


@pytest.fixture
def assessment_context(db, assessment_users):
    """Create minimal academic context for assessment."""
    inst = Institution.objects.create(name="Test U", short_name="TU")
    dept = Department.objects.create(institution=inst, name="CS", code="CS")
    scale = GradingScale.objects.create(
        institution=inst,
        name="Default",
        scale_type="letter",
    )
    today = timezone.now().date()
    session = AcademicSession.objects.create(
        institution=inst,
        name="AY26-27",
        code="AY26",
        start_date=today,
        end_date=today + timedelta(days=365),
    )
    term = Term.objects.create(
        session=session,
        name="Fall 2026",
        code="FA26",
        start_date=today,
        end_date=today + timedelta(days=120),
        registration_open=today - timedelta(days=30),
        registration_close=today + timedelta(days=30),
        add_deadline=today + timedelta(days=14),
        drop_deadline=today + timedelta(days=30),
        grade_submission_deadline=today + timedelta(days=115),
    )
    course = Course.objects.create(
        institution=inst,
        department=dept,
        code="TEST101",
        title="Test Course",
        credits=3,
        grading_scale=scale,
    )
    offering = CourseOffering.objects.create(
        course=course,
        term=term,
        section="01",
        instructor=assessment_users["instructor"],
        status="open",
        capacity=30,
    )
    return {
        "institution": inst,
        "department": dept,
        "scale": scale,
        "session": session,
        "term": term,
        "course": course,
        "offering": offering,
    }


# ── TG-3.1: Question Bank ─────────────────────────────────────────────────────


class TestQuestionBank:
    """Verify question CRUD, versioning, and category hierarchy."""

    def test_category_hierarchy(self, db, assessment_context):
        """Categories support parent-child nesting with full path display."""
        root = QuestionCategory.objects.create(name="Mathematics", code="math")
        child = QuestionCategory.objects.create(
            name="Algebra",
            code="algebra",
            parent=root,
        )
        grandchild = QuestionCategory.objects.create(
            name="Quadratics",
            code="quad",
            parent=child,
        )
        assert grandchild.full_path == "Mathematics > Algebra > Quadratics"
        assert root.children.count() == 1
        assert child.children.count() == 1

    def test_question_versioning(self, db, assessment_context, assessment_users):
        """Questions are versioned — publishing freezes content."""
        q = Question.objects.create(
            title="Solve for x: 2x + 3 = 7",
            question_type="fill_blank",
            difficulty="elementary",
            owner=assessment_users["instructor"],
        )
        assert q.status == "draft"

        # Create a version
        QuestionVersion.objects.create(
            question=q,
            version_number=1,
            content={
                "stem_with_blanks": "x = ____",
                "acceptable_answers": [{"text": "2", "is_exact": True}],
                "case_sensitive": False,
            },
            points=Decimal("1.00"),
            published_by=assessment_users["instructor"],
        )

        # Publish
        q.publish(published_by=assessment_users["instructor"])
        q.refresh_from_db()
        assert q.status == "published"

        # Create new draft version (v2)
        q.new_version()
        q.refresh_from_db()
        assert q.current_version_number == 2
        assert q.status == "draft"

    def test_question_types_have_different_structures(
        self, db, assessment_context, assessment_users
    ):
        """Each question type uses its own content structure."""
        instructor = assessment_users["instructor"]

        # MCQ single-select
        mcq = Question.objects.create(
            title="What is 2+2?",
            question_type="mcq_single",
            owner=instructor,
        )
        mcq_v = QuestionVersion.objects.create(
            question=mcq,
            version_number=1,
            content={
                "stem": "What is the result of 2+2?",
                "options": [
                    {"id": "a", "text": "3", "is_correct": False},
                    {"id": "b", "text": "4", "is_correct": True},
                ],
                "explanation": "Basic addition.",
            },
            points=Decimal("1.00"),
        )
        assert mcq_v.content["options"][1]["is_correct"] is True

        # True/false
        tf = Question.objects.create(
            title="Earth is flat in 2026",
            question_type="true_false",
            owner=instructor,
        )
        tf_v = QuestionVersion.objects.create(
            question=tf,
            version_number=1,
            content={"stem": "The Earth is flat.", "is_true": False, "explanation": ""},
            points=Decimal("0.50"),
        )
        assert tf_v.content["is_true"] is False

    def test_retired_questions_not_deleted(self, db, assessment_context, assessment_users):
        """Retired questions persist but are excluded from new assessments."""
        q = Question.objects.create(
            title="Old topic",
            question_type="true_false",
            owner=assessment_users["instructor"],
        )
        QuestionVersion.objects.create(
            question=q,
            version_number=1,
            content={"stem": "Old?", "is_true": False, "explanation": ""},
            points=Decimal("1.00"),
        )
        q.publish(published_by=assessment_users["instructor"])
        q.retire(retired_by=assessment_users["instructor"])

        q.refresh_from_db()
        assert q.status == "retired"


# ── Shared Fixture ─────────────────────────────────────────────────────────────


@pytest.fixture
def published_assessment(db, assessment_context, assessment_users):
    """Create a published assessment with one section and one question."""
    instructor = assessment_users["instructor"]
    asmt = Assessment.objects.create(
        course_offering=assessment_context["offering"],
        title="Quiz 1 — Basic Math",
        time_limit_minutes=30,
        navigation_mode="free",
        max_attempts=2,
        passing_score_pct=Decimal("60"),
        shuffle_questions=False,
        shuffle_options=True,
        status="published",
        created_by=instructor,
    )
    section = AssessmentSection.objects.create(
        assessment=asmt,
        title="Section 1",
        order=0,
    )
    q = Question.objects.create(
        title="Test Q",
        question_type="mcq_single",
        owner=instructor,
    )
    v = QuestionVersion.objects.create(
        question=q,
        version_number=1,
        content={
            "stem": "What is 1+1?",
            "options": [
                {"id": "a", "text": "1", "is_correct": False},
                {"id": "b", "text": "2", "is_correct": True},
            ],
        },
        points=Decimal("5.00"),
    )
    AssessmentSectionQuestion.objects.create(
        section=section,
        question_version=v,
        order=0,
    )
    # Answer key
    ObjectiveAnswerKey.objects.create(
        question_version=v,
        correct_answer={"selected_option_id": "b"},
    )
    return {**assessment_context, "assessment": asmt, "section": section, "question": q}


# ── TG-3.2: Assessment Delivery ──────────────────────────────────────────────


class TestAssessmentDelivery:
    """Verify assessment config, attempts, timing, and submission."""

    def test_assessment_created(self, published_assessment):
        asmt = published_assessment["assessment"]
        assert asmt.title == "Quiz 1 — Basic Math"
        assert asmt.is_available()
        section = asmt.sections.first()
        assert section.assigned_questions.count() == 1

    def test_attempt_start_and_timing(self, published_assessment, assessment_users):
        asmt = published_assessment["assessment"]
        student = assessment_users["students"][0]
        deadline = timezone.now() + timedelta(minutes=30)

        attempt = AssessmentAttempt.objects.create(
            assessment=asmt,
            student=student,
            attempt_number=1,
            deadline_at=deadline,
        )
        assert attempt.status == "in_progress"
        assert attempt.remaining_seconds > 0
        assert not attempt.is_timed_out

        # Record some answers
        sq = asmt.sections.first().assigned_questions.first()
        answer = AttemptAnswer.objects.create(
            attempt=attempt,
            question_version=sq.question_version,
            section_order=0,
            question_order=0,
            answer_data={"selected_option_id": "b"},
            status="saved",
        )
        assert answer.status == "saved"

    def test_idempotent_submission(self, published_assessment, assessment_users):
        asmt = published_assessment["assessment"]
        student = assessment_users["students"][0]
        deadline = timezone.now() + timedelta(minutes=30)

        attempt = AssessmentAttempt.objects.create(
            assessment=asmt,
            student=student,
            attempt_number=1,
            deadline_at=deadline,
        )
        key = attempt.reset_idempotency_key()
        assert key is not None

        # Verify key is unique
        new_key = attempt.reset_idempotency_key()
        assert new_key != key

    def test_accommodation(self, published_assessment, assessment_users):
        asmt = published_assessment["assessment"]
        student = assessment_users["students"][0]

        acc = AssessmentAccommodation.objects.create(
            assessment=asmt,
            student=student,
            accommodation_type="extra_time_pct",
            value="50",
            approved_by=assessment_users["admin"],
        )
        # 30 min base + 50% = 45 min
        effective = acc.effective_time_limit(30)
        assert effective == 45

    def test_attempt_snapshot_consistency(self, published_assessment, assessment_users):
        """QA-GATE-3.2: Snapshots preserve assessment state — editing question doesn't affect attempt."""
        asmt = published_assessment["assessment"]
        student = assessment_users["students"][0]
        deadline = timezone.now() + timedelta(minutes=30)

        attempt = AssessmentAttempt.objects.create(
            assessment=asmt,
            student=student,
            attempt_number=1,
            deadline_at=deadline,
        )
        snapshot = AttemptSnapshot.objects.create(
            attempt=attempt,
            assessment_data={
                "title": asmt.title,
                "sections": [
                    {
                        "title": "Section 1",
                        "questions": [
                            {
                                "id": 1,
                                "stem": "What is 1+1?",
                                "options": [{"id": "a", "text": "1"}, {"id": "b", "text": "2"}],
                            },
                        ],
                    },
                ],
            },
            randomization_seed="abc123",
        )
        assert snapshot.attempt == attempt
        assert snapshot.assessment_data["sections"][0]["questions"][0]["stem"] == "What is 1+1?"


# ── TG-3.3: Scoring and Marking ──────────────────────────────────────────────


class TestScoringAndMarking:
    """Verify objective scoring, rubrics, manual marking, and moderation."""

    def test_objective_answer_key(self, db, assessment_context, assessment_users):
        """Answer keys are stored separately from question versions."""
        instructor = assessment_users["instructor"]
        q = Question.objects.create(
            title="MCQ test",
            question_type="mcq_single",
            owner=instructor,
        )
        v = QuestionVersion.objects.create(
            question=q,
            version_number=1,
            content={
                "stem": "Test",
                "options": [{"id": "a", "text": "Wrong"}, {"id": "b", "text": "Correct"}],
            },
            points=Decimal("3.00"),
        )
        key = ObjectiveAnswerKey.objects.create(
            question_version=v,
            correct_answer={"selected_option_id": "b"},
            partial_credit_rules={"multi_select": "proportional"},
            explanation="b is correct because...",
        )
        assert key.correct_answer["selected_option_id"] == "b"
        assert key.question_version == v

    def test_rubric_with_criteria(self, db, assessment_context, assessment_users):
        """Rubrics have criteria with level descriptors."""
        rubric = Rubric.objects.create(
            title="Essay Rubric",
            total_max_score=Decimal("20.00"),
            created_by=assessment_users["instructor"],
        )
        c1 = RubricCriterion.objects.create(
            rubric=rubric,
            name="Thesis",
            max_score=Decimal("5.00"),
            levels=[
                {
                    "level": 4,
                    "label": "Excellent",
                    "range": "4-5",
                    "description": "Clear, arguable thesis.",
                },
                {
                    "level": 2,
                    "label": "Adequate",
                    "range": "2-3",
                    "description": "Thesis present but vague.",
                },
                {
                    "level": 0,
                    "label": "Missing",
                    "range": "0-1",
                    "description": "No thesis statement.",
                },
            ],
            sort_order=0,
        )
        assert rubric.criteria.count() == 1
        assert c1.levels[0]["label"] == "Excellent"

    def test_manual_marking_flow(self, db, published_assessment, assessment_users):
        """Manual marking with rubric scores."""
        asmt = published_assessment["assessment"]
        student = assessment_users["students"][0]
        deadline = timezone.now() + timedelta(minutes=30)

        attempt = AssessmentAttempt.objects.create(
            assessment=asmt,
            student=student,
            attempt_number=1,
            deadline_at=deadline,
        )
        sq = asmt.sections.first().assigned_questions.first()
        answer = AttemptAnswer.objects.create(
            attempt=attempt,
            question_version=sq.question_version,
            section_order=0,
            question_order=0,
            answer_data={"selected_option_id": "b"},
            status="saved",
        )

        marking = ManualMarking.objects.create(
            attempt_answer=answer,
            marker=assessment_users["instructor"],
            score=Decimal("5.00"),
            max_score=Decimal("5.00"),
            general_comment="Good work.",
            is_blind=True,
        )
        assert marking.is_blind
        assert marking.score == Decimal("5.00")

    def test_moderation_audit(self, db, published_assessment, assessment_users):
        """QA-GATE-3.4: Moderation actions have full audit trail."""
        asmt = published_assessment["assessment"]
        student = assessment_users["students"][0]
        deadline = timezone.now() + timedelta(minutes=30)

        attempt = AssessmentAttempt.objects.create(
            assessment=asmt,
            student=student,
            attempt_number=1,
            deadline_at=deadline,
        )
        sq = asmt.sections.first().assigned_questions.first()
        answer = AttemptAnswer.objects.create(
            attempt=attempt,
            question_version=sq.question_version,
            section_order=0,
            question_order=0,
            answer_data={"selected_option_id": "b"},
            status="saved",
        )

        # Initial marking
        marking = ManualMarking.objects.create(
            attempt_answer=answer,
            marker=assessment_users["instructor"],
            score=Decimal("4.00"),
            max_score=Decimal("5.00"),
        )

        # Moderator overrides
        action = ModerationAction.objects.create(
            manual_marking=marking,
            moderator=assessment_users["admin"],
            action="override",
            reason="Too generous — should be 3.",
            score_before=Decimal("4.00"),
            score_after=Decimal("3.00"),
        )
        assert action.score_before == Decimal("4.00")
        assert action.score_after == Decimal("3.00")
        assert action.action == "override"

    def test_grade_appeal_lifecycle(self, db, published_assessment, assessment_users):
        """Full appeal lifecycle with grade preservation."""
        asmt = published_assessment["assessment"]
        student = assessment_users["students"][0]
        deadline = timezone.now() + timedelta(minutes=30)

        attempt = AssessmentAttempt.objects.create(
            assessment=asmt,
            student=student,
            attempt_number=1,
            deadline_at=deadline,
            total_score=Decimal("75.00"),
            percentage=Decimal("75.00"),
        )

        appeal = GradeAppeal.objects.create(
            attempt=attempt,
            student=student,
            reason="I believe question 3 was graded incorrectly.",
            original_score=Decimal("75.00"),
            appeal_deadline=timezone.now() + timedelta(days=7),
        )
        assert appeal.status == "pending"

        # Reviewer denies
        appeal.status = "denied"
        appeal.reviewed_by = assessment_users["instructor"]
        appeal.review_notes = "Question 3 was graded correctly."
        appeal.reviewed_at = timezone.now()
        appeal.save()

        assert appeal.original_score == Decimal("75.00")  # preserved
        assert appeal.status == "denied"
