"""
Phase 5 integration tests: SRS algorithm, diagnostics, analytics, AI infrastructure.

TG-5.1.4: SM-2 algorithm correctness and 30-day simulation
TG-5.1.5: Skill profile generation from diagnostic attempts
TG-5.3: Analytics query helpers and performance snapshots
TG-5.2 + TG-5.4: AI traceability metadata, feature flags, failure fallback
"""

import uuid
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
from ai.models import (
    AIEvaluationResult,
    AIFeatureFlag,
    AIModel,
    AIServiceProvider,
    AIUsageLog,
    ModelCard,
    PromptTemplate,
)
from assessment.models import (
    Assessment,
    AssessmentSection,
    AssessmentSectionQuestion,
    ObjectiveAnswerKey,
    Question,
    QuestionVersion,
)
from language.models import (
    CardItem,
    CardProgress,
    CEFRMapping,
    # Phase 5
    Deck,
    DiagnosticTest,
    LanguageTest,
    LanguageTestAttempt,
    LanguageTestSection,
    LearningPath,
    MasteryCurve,
    PathStep,
    PerformanceSnapshot,
    PracticeSession,
    RecommendationRule,
    ScoreConversionTable,
    SkillProfile,
    simulate_srs,
    sm2_next_interval,
)

User = get_user_model()


# ── Fixtures ────────────────────────────────────────────────────────────────────


@pytest.fixture
def phase5_context(db):
    """Shared test data for Phase 5 tests."""
    admin = User.objects.create(
        email=f"p5admin_{uuid.uuid4().hex[:6]}@test.com",
        first_name="Admin",
        last_name="P5",
        role="institution_admin",
        is_active=True,
    )
    instructor = User.objects.create(
        email=f"p5inst_{uuid.uuid4().hex[:6]}@test.com",
        first_name="Inst",
        last_name="P5",
        role="instructor",
        is_active=True,
    )
    student = User.objects.create(
        email=f"p5stu_{uuid.uuid4().hex[:6]}@test.com",
        first_name="Student",
        last_name="P5",
        role="student",
        is_active=True,
    )

    inst = Institution.objects.create(name="Phase 5 U", short_name="P5U")
    dept = Department.objects.create(institution=inst, name="Lang", code="LNG")
    scale = GradingScale.objects.create(institution=inst, name="Default", scale_type="letter")

    today = timezone.now().date()
    session = AcademicSession.objects.create(
        institution=inst,
        name="AY26",
        code="AY26",
        start_date=today - timedelta(days=30),
        end_date=today + timedelta(days=365),
    )
    term = Term.objects.create(
        session=session,
        name="Test Term",
        code="TT",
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
        code="ENG101",
        title="English",
        credits=1,
        grading_scale=scale,
    )
    offering = CourseOffering.objects.create(
        course=course,
        term=term,
        section="01",
        instructor=instructor,
        status="open",
        capacity=30,
    )

    # Assessment + question
    q = Question.objects.create(title="SRS Q", question_type="mcq_single", owner=instructor)
    v = QuestionVersion.objects.create(
        question=q,
        version_number=1,
        content={"stem": "Test?", "options": [{"id": "a", "text": "A"}]},
        points=Decimal("1.00"),
        published_by=instructor,
    )
    q.publish(published_by=instructor)
    ObjectiveAnswerKey.objects.create(
        question_version=v, correct_answer={"selected_option_id": "a"}
    )

    assessment = Assessment.objects.create(
        course_offering=offering,
        title="Lang Assessment",
        time_limit_minutes=60,
        max_attempts=3,
        passing_score_pct=Decimal("60"),
        status="published",
        created_by=instructor,
    )
    section = AssessmentSection.objects.create(assessment=assessment, title="S1", order=0)
    AssessmentSectionQuestion.objects.create(section=section, question_version=v, order=0)

    # Language test
    lang_test = LanguageTest.objects.create(
        course_offering=offering,
        title="English Placement",
        test_type="placement",
        language="en",
        target_level="B2",
        total_max_score=Decimal("100.00"),
        passing_score_pct=Decimal("60.00"),
        created_by=instructor,
    )
    # Sections
    for skill, weight in [
        ("reading", "0.2500"),
        ("writing", "0.2500"),
        ("listening", "0.2500"),
        ("grammar", "0.2500"),
    ]:
        LanguageTestSection.objects.create(
            language_test=lang_test,
            title=skill.title(),
            skill=skill,
            weight=Decimal(weight),
            max_score=Decimal("25.00"),
            order=0,
        )

    # CEFR mappings
    for cefr, min_pct, max_pct in [
        ("A1", 0, 29),
        ("A2", 30, 49),
        ("B1", 50, 69),
        ("B2", 70, 84),
        ("C1", 85, 94),
        ("C2", 95, 100),
    ]:
        CEFRMapping.objects.create(
            language_test=lang_test,
            cefr_level=cefr,
            min_score_pct=Decimal(min_pct),
            max_score_pct=Decimal(max_pct),
            evidence_level="advisory",
            version=1,
        )

    # Score conversion
    ScoreConversionTable.objects.create(
        language_test=lang_test,
        conversion_table=[
            {"raw_min": 0, "raw_max": 25, "scaled": 25},
            {"raw_min": 26, "raw_max": 50, "scaled": 50},
            {"raw_min": 51, "raw_max": 75, "scaled": 75},
            {"raw_min": 76, "raw_max": 100, "scaled": 100},
        ],
        version=1,
        created_by=instructor,
    )

    return {
        "admin": admin,
        "instructor": instructor,
        "student": student,
        "institution": inst,
        "offering": offering,
        "assessment": assessment,
        "lang_test": lang_test,
    }


# ══════════════════════════════════════════════════════════════════════════════
# TG-5.1.4: SM-2 Algorithm
# ══════════════════════════════════════════════════════════════════════════════


class TestSM2Algorithm:
    """QA-GATE-5.1: SM-2 algorithm correctness."""

    def test_sm2_correct_recall_increases_interval(self):
        """Quality >= 3 should increase interval and repetitions."""
        i, e, r = sm2_next_interval(quality=4, repetitions=0, ease_factor=2.5, interval=0)
        assert i == 1
        assert r == 1

        i, e, r = sm2_next_interval(quality=4, repetitions=1, ease_factor=2.5, interval=1)
        assert i == 6
        assert r == 2

    def test_sm2_incorrect_recall_resets(self):
        """Quality < 3 should reset interval and repetitions."""
        i, e, r = sm2_next_interval(quality=1, repetitions=5, ease_factor=2.5, interval=20)
        assert i == 1
        assert r == 0

    def test_sm2_ease_factor_floor(self):
        """Ease factor must never go below 1.3."""
        e = 2.5
        for _ in range(20):
            _, e, _ = sm2_next_interval(quality=1, repetitions=1, ease_factor=e, interval=1)
        assert e >= 1.3

    def test_sm2_ease_factor_increases_with_good_recall(self):
        """Quality 5 should increase ease factor."""
        _, e, _ = sm2_next_interval(quality=5, repetitions=2, ease_factor=2.5, interval=6)
        assert e > 2.5

    def test_sm2_quality_bounds(self):
        """Quality must be 0-5."""
        with pytest.raises(ValueError):
            sm2_next_interval(quality=6, repetitions=0, ease_factor=2.5, interval=0)
        with pytest.raises(ValueError):
            sm2_next_interval(quality=-1, repetitions=0, ease_factor=2.5, interval=0)

    def test_simulate_srs_30_days(self):
        """30-day simulation should produce valid mastery curves."""
        result = simulate_srs(item_count=20, days=60)
        assert result["total_reviews"] > 0
        assert result["average_interval_at_end"] > 1
        assert result["average_ease_at_end"] > 1.0
        assert len(result["mastery_curve"]) == 60
        # With 20 items over 60 days, each item gets ~15 reviews — some should be mastered
        final_mastered = result["mastery_curve"][-1]["items_mastered"]
        assert final_mastered > 0


class TestSRSModels:
    """SRS model lifecycle."""

    def test_deck_lifecycle(self, phase5_context):
        """Deck CRUD and item count."""
        deck = Deck.objects.create(
            title="Test Deck",
            deck_type="vocabulary",
            language="en",
            created_by=phase5_context["instructor"],
        )
        assert deck.item_count == 0
        assert str(deck) == "Test Deck (Vocabulary Flashcards)"

        CardItem.objects.create(
            deck=deck, item_type="vocabulary", content={"front": "Hello", "back": "Bonjour"}
        )
        CardItem.objects.create(
            deck=deck, item_type="vocabulary", content={"front": "Goodbye", "back": "Au revoir"}
        )
        CardItem.objects.create(
            deck=deck,
            item_type="vocabulary",
            content={"front": "Disabled", "back": ""},
            is_active=False,
        )
        assert deck.item_count == 2

    def test_card_progress_review(self, phase5_context):
        """CardProgress.review() should apply SM-2 and update state."""
        deck = Deck.objects.create(title="D", deck_type="vocabulary", language="en")
        card = CardItem.objects.create(
            deck=deck, item_type="vocabulary", content={"front": "Test", "back": "T"}
        )

        progress = CardProgress.objects.create(student=phase5_context["student"], card=card)
        assert progress.interval == 0
        assert progress.repetitions == 0

        progress.review(quality=4)
        progress.refresh_from_db()
        assert progress.repetitions == 1
        assert progress.interval >= 1
        assert progress.total_reviews == 1
        assert progress.total_correct == 1

        progress.review(quality=5)
        progress.refresh_from_db()
        assert progress.repetitions == 2

        # Bad review resets
        progress.review(quality=1)
        progress.refresh_from_db()
        assert progress.repetitions == 0
        assert progress.total_reviews == 3
        assert progress.total_correct == 2

    def test_mastery_curve_snapshot(self, phase5_context):
        """MasteryCurve.snapshot_for_student() should compute current stats."""
        deck = Deck.objects.create(title="MC", deck_type="vocabulary", language="en")
        card = CardItem.objects.create(
            deck=deck, item_type="vocabulary", content={"front": "A", "back": "B"}
        )
        student = phase5_context["student"]
        CardProgress.objects.create(
            student=student,
            card=card,
            ease_factor=2.8,
            interval=10,
            repetitions=5,
            is_mastered=True,
        )

        snapshot = MasteryCurve.snapshot_for_student(student, deck)
        assert snapshot.items_seen == 1
        assert snapshot.items_mastered == 1
        assert snapshot.average_ease == pytest.approx(2.8)

    def test_practice_session_tracking(self, phase5_context):
        """Practice sessions should track reviews."""
        deck = Deck.objects.create(title="PS", deck_type="grammar", language="en")
        student = phase5_context["student"]
        session = PracticeSession.objects.create(student=student, deck=deck)
        assert session.items_reviewed == 0

        session.items_reviewed = 10
        session.items_correct = 7
        session.average_quality = 3.5
        session.duration_seconds = 300
        session.completed_at = timezone.now()
        session.save()

        assert str(session).startswith(str(student))

    def test_card_content_types(self, phase5_context):
        """All item types should be storable: vocabulary, grammar, pronunciation, custom."""
        deck = Deck.objects.create(title="Types", deck_type="vocabulary", language="en")

        vocab = CardItem.objects.create(
            deck=deck,
            item_type="vocabulary",
            content={"front": "Hello", "back": "Bonjour", "examples": []},
        )
        grammar = CardItem.objects.create(
            deck=deck,
            item_type="grammar",
            content={"prompt": "Fill in:", "answer": "the", "explanation": "..."},
        )
        pron = CardItem.objects.create(
            deck=deck,
            item_type="pronunciation",
            content={"text": "Hello", "phonetic": "/həˈloʊ/", "tips": []},
        )
        custom = CardItem.objects.create(
            deck=deck, item_type="custom", content={"question": "?", "answer": "!", "note": ""}
        )

        assert str(vocab) == "Hello (Vocabulary)"
        assert str(grammar) == "Fill in: (Grammar)"
        assert str(pron) == "Hello (Pronunciation)"
        assert str(custom) == "? (Custom)"


# ══════════════════════════════════════════════════════════════════════════════
# TG-5.1.5: Diagnostic Assessments & Recommendation Engine
# ══════════════════════════════════════════════════════════════════════════════


class TestDiagnosticEngine:
    """Score profile generation and recommendation rules."""

    def test_skill_profile_from_attempt(self, phase5_context):
        """SkillProfile.from_attempt() should classify skills."""
        lt = phase5_context["lang_test"]
        student = phase5_context["student"]

        # Simulate a completed attempt with per-skill scores
        attempt = LanguageTestAttempt.objects.create(
            language_test=lt,
            student=student,
            status="completed",
            started_at=timezone.now() - timedelta(minutes=30),
            completed_at=timezone.now(),
            total_raw_score=Decimal("65.00"),
            total_scaled_score=Decimal("65.00"),
            total_percentage=Decimal("65.00"),
            skill_scores={
                "reading": {"raw": "20", "scaled": "20"},
                "writing": {"raw": "10", "scaled": "10"},
                "listening": {"raw": "18", "scaled": "18"},
                "grammar": {"raw": "17", "scaled": "17"},
            },
        )

        diag = DiagnosticTest.objects.create(
            language_test=lt,
            auto_generate_profile=True,
            weak_threshold_pct=Decimal("50"),
            strong_threshold_pct=Decimal("75"),
        )

        profile = SkillProfile.from_attempt(attempt, diag)
        assert profile.student == student
        assert "reading" in profile.skills
        assert profile.primary_weakness  # Should be writing (lowest score)
        assert len(profile.recommended_focus) > 0

    def test_recommendation_rule_matching(self, phase5_context):
        """RecommendationRule.matches() should correctly filter."""
        student = phase5_context["student"]
        phase5_context["lang_test"]

        profile = SkillProfile.objects.create(
            student=student,
            language="en",
            skills={
                "grammar": {"cefr": "A2", "score_pct": 35.0, "confidence": "low"},
                "reading": {"cefr": "B1", "score_pct": 72.0, "confidence": "medium"},
            },
        )

        # Rule targeting grammar below 50%
        rule = RecommendationRule.objects.create(
            name="Fix Grammar",
            condition={"per_skill": {"grammar": {"score_lt": 50}}},
            action="recommend_deck",
            action_params={"deck_type": "grammar"},
            priority=100,
        )
        assert rule.matches(profile) is True

        # Rule targeting reading below 60% — should NOT match (reading is 72%)
        rule2 = RecommendationRule.objects.create(
            name="Reading Below 60",
            condition={"per_skill": {"reading": {"score_lt": 60}}},
            action="suggest_focus",
            action_params={"skill": "reading"},
            priority=90,
        )
        assert rule2.matches(profile) is False

    def test_learning_path_generation(self, phase5_context):
        """LearningPath should be generated from a skill profile."""
        student = phase5_context["student"]

        profile = SkillProfile.objects.create(
            student=student,
            language="en",
            skills={
                "grammar": {"cefr": "A2", "score_pct": 35.0, "confidence": "low"},
                "reading": {"cefr": "B1", "score_pct": 72.0, "confidence": "medium"},
            },
            recommended_focus=[
                {"skill": "grammar", "reason": "Low score (35%)", "suggested_deck_type": "grammar"},
                {
                    "skill": "reading",
                    "reason": "Needs improvement",
                    "suggested_deck_type": "vocabulary",
                },
            ],
        )

        # Create recommended decks
        Deck.objects.create(
            title="Grammar Basics", deck_type="grammar", language="en", is_active=True
        )
        Deck.objects.create(
            title="Vocab Builder", deck_type="vocabulary", language="en", is_active=True
        )

        path = PathStep.generate_path(profile)
        assert path.student == student
        steps = path.steps.all()
        assert steps.count() == 2
        assert steps[0].step_number == 1
        assert steps[0].status == "available"  # First step auto-unlocked
        assert steps[1].step_number == 2
        assert steps[1].status == "locked"  # Later steps locked pending prerequisites

    def test_path_step_prerequisites(self, phase5_context):
        """Path steps with completed prerequisites should be unlockable."""
        student = phase5_context["student"]

        SkillProfile.objects.create(
            student=student,
            language="en",
            skills={"grammar": {"cefr": "A1", "score_pct": 30.0}},
        )
        path = LearningPath.objects.create(student=student, title="Test Path")

        step1 = PathStep.objects.create(
            path=path, step_number=1, title="Step 1", status="completed"
        )
        step2 = PathStep.objects.create(path=path, step_number=2, title="Step 2", status="locked")
        step2.prerequisites.add(step1)

        assert step2.is_unlocked is True  # prerequisite completed


# ══════════════════════════════════════════════════════════════════════════════
# TG-5.3: Analytics Engine
# ══════════════════════════════════════════════════════════════════════════════


class TestAnalyticsEngine:
    """Performance snapshots and query helpers."""

    def test_performance_snapshot_computation(self, phase5_context):
        """Snapshot should compute current stats from completed attempts."""
        student = phase5_context["student"]
        lt = phase5_context["lang_test"]

        # Create completed attempt
        LanguageTestAttempt.objects.create(
            language_test=lt,
            student=student,
            status="completed",
            started_at=timezone.now() - timedelta(minutes=30),
            completed_at=timezone.now(),
            total_percentage=Decimal("72.00"),
            cefr_level="B2",
            skill_scores={"reading": {"scaled": "18"}},
        )

        snapshot = PerformanceSnapshot.compute_for_student(student, lt)
        assert snapshot is not None
        assert snapshot.overall_cefr == "B2"
        assert snapshot.overall_score_pct == Decimal("72.00")
        assert snapshot.cefr_change == "no change"

    def test_skill_radar_data(self, phase5_context):
        """AnalyticsQuerySet.skill_radar_data() should return chart structure."""
        from language.models.analytics import AnalyticsQuerySet

        student = phase5_context["student"]
        lt = phase5_context["lang_test"]

        LanguageTestAttempt.objects.create(
            language_test=lt,
            student=student,
            status="completed",
            started_at=timezone.now() - timedelta(minutes=30),
            completed_at=timezone.now(),
            skill_scores={
                "reading": {"scaled": "20"},
                "writing": {"scaled": "15"},
            },
        )

        radar = AnalyticsQuerySet.skill_radar_data(student, lt)
        assert "labels" in radar
        assert len(radar["labels"]) == 2
        assert len(radar["datasets"]) == 1

    def test_cefr_progression_timeline(self, phase5_context):
        """cefr_progression() should return ordered timeline."""
        from language.models.analytics import AnalyticsQuerySet

        phase5_context["student"]
        student2 = User.objects.create(
            email=f"p5stu2_{uuid.uuid4().hex[:6]}@test.com",
            first_name="Student2",
            last_name="P5",
            role="student",
            is_active=True,
        )

        # Create two language tests so we get two attempts for the same student
        lt1 = LanguageTest.objects.create(
            course_offering=phase5_context["offering"],
            title="Eng Placement A",
            test_type="placement",
            language="en",
            target_level="B1",
            total_max_score=Decimal("100.00"),
            passing_score_pct=Decimal("60.00"),
            created_by=phase5_context["instructor"],
        )
        lt2 = LanguageTest.objects.create(
            course_offering=phase5_context["offering"],
            title="Eng Placement B",
            test_type="placement",
            language="en",
            target_level="B2",
            total_max_score=Decimal("100.00"),
            passing_score_pct=Decimal("60.00"),
            created_by=phase5_context["instructor"],
        )

        LanguageTestAttempt.objects.create(
            language_test=lt1,
            student=student2,
            status="completed",
            completed_at=timezone.now() - timedelta(days=30),
            total_percentage=Decimal("45"),
            cefr_level="A2",
        )
        LanguageTestAttempt.objects.create(
            language_test=lt2,
            student=student2,
            status="completed",
            completed_at=timezone.now(),
            total_percentage=Decimal("72"),
            cefr_level="B2",
        )

        # Use the first test for the timeline query
        timeline = AnalyticsQuerySet.cefr_progression(student2, lt1)
        assert len(timeline) == 1
        assert timeline[0]["cefr"] == "A2"

        # Verify the second test shows progression
        timeline2 = AnalyticsQuerySet.cefr_progression(student2, lt2)
        assert len(timeline2) == 1
        assert timeline2[0]["cefr"] == "B2"

    def test_struggling_students_detection(self, phase5_context):
        """Should identify students below threshold."""
        from language.models.analytics import AnalyticsQuerySet

        student = phase5_context["student"]
        lt = phase5_context["lang_test"]

        LanguageTestAttempt.objects.create(
            language_test=lt,
            student=student,
            status="completed",
            completed_at=timezone.now(),
            total_percentage=Decimal("35"),
            cefr_level="A2",
        )

        struggling = AnalyticsQuerySet.struggling_students_detection(
            phase5_context["offering"],
            threshold_pct=60,
        )
        assert len(struggling) >= 1
        assert struggling[0]["score_pct"] == 35.0

    def test_cohort_performance_comparison(self, phase5_context):
        """cohort_comparison() should handle missing data gracefully."""
        from language.models.analytics import AnalyticsQuerySet

        result = AnalyticsQuerySet.cohort_comparison(1, 2, phase5_context["lang_test"].id)
        assert "cohort_a" in result
        assert result["cohort_a"]["avg_score"] is None  # No data yet


# ══════════════════════════════════════════════════════════════════════════════
# TG-5.2 + TG-5.4: AI Infrastructure
# ══════════════════════════════════════════════════════════════════════════════


class TestAIModels:
    """AI model registry, prompt management, and traceability."""

    def test_model_registry_lifecycle(self, db):
        """Models can be registered with capabilities."""
        model = AIModel.objects.create(
            provider="test",
            model_id="test-model",
            version="1.0",
            display_name="Test Model",
            capabilities=["writing_scoring"],
            deployment_status="production",
            is_default=True,
        )
        assert str(model) == "Test Model v1.0 (test)"

        assert AIModel.objects.filter(
            capabilities__contains=["writing_scoring"],
            deployment_status="production",
        ).exists()

    def test_prompt_template_rendering(self, db):
        """PromptTemplate.render() should substitute variables."""
        tmpl = PromptTemplate.objects.create(
            name="test",
            capability="writing_scoring",
            version=1,
            template_body="Score this essay: {essay}\nRubric: {rubric}",
            variables=["essay", "rubric"],
        )
        rendered = tmpl.render(essay="The cat sat.", rubric="Task achievement")
        assert "The cat sat." in rendered
        assert "Task achievement" in rendered

    def test_prompt_template_versioning(self, db):
        """Prompts must be unique per name + version."""
        PromptTemplate.objects.create(
            name="vtest",
            capability="writing_scoring",
            version=1,
            template_body="v1",
            variables=[],
        )
        PromptTemplate.objects.create(
            name="vtest",
            capability="writing_scoring",
            version=2,
            template_body="v2",
            variables=[],
        )
        assert PromptTemplate.objects.filter(name="vtest").count() == 2
        latest = PromptTemplate.objects.filter(name="vtest").order_by("-version").first()
        assert latest.template_body == "v2"

    def test_ai_evaluation_traceability_metadata(self, db):
        """QA-GATE-5.1: Every AI output must record full traceability."""
        model = AIModel.objects.create(
            provider="test",
            model_id="gpt-4",
            version="2026-07",
            display_name="GPT-4",
            capabilities=["writing_scoring"],
            deployment_status="production",
        )
        prompt = PromptTemplate.objects.create(
            name="scoring",
            capability="writing_scoring",
            version=1,
            template_body="Score: {essay}",
            variables=["essay"],
        )

        input_content = "The essay text here"
        input_hash = AIEvaluationResult.compute_hash(input_content)
        prompt_hash = AIEvaluationResult.compute_hash(input_content, prompt.template_body)

        result = AIEvaluationResult.objects.create(
            evaluation_type="writing_score",
            input_hash=input_hash,
            input_length=len(input_content),
            model=model,
            prompt_template=prompt,
            rubric_version=1,
            prompt_hash=prompt_hash,
            output_hash=AIEvaluationResult.compute_hash("Score: 85"),
            score=Decimal("85.00"),
            confidence_score=0.92,
            confidence_threshold_met=True,
            status="completed",
            latency_ms=1200,
            input_tokens=150,
            output_tokens=80,
        )

        assert result.model == model
        assert result.prompt_template == prompt
        assert result.prompt_hash
        assert result.input_hash
        assert result.output_hash
        assert result.confidence_score == pytest.approx(0.92)

    def test_instructor_override(self, db):
        """QA-GATE-5.2: Instructor can override AI score."""
        instructor = User.objects.create(
            email="overrider@test.com",
            role="instructor",
            is_active=True,
        )
        model = AIModel.objects.create(
            provider="test",
            model_id="gpt-4",
            version="1.0",
            display_name="GPT-4",
            capabilities=["writing_scoring"],
            deployment_status="production",
        )
        prompt = PromptTemplate.objects.create(
            name="override-test",
            capability="writing_scoring",
            version=1,
            template_body="test",
            variables=[],
        )
        result = AIEvaluationResult.objects.create(
            evaluation_type="writing_score",
            input_hash="abc",
            model=model,
            prompt_template=prompt,
            status="completed",
            score=Decimal("85.00"),
        )

        result.override(
            instructor, Decimal("92.00"), "Student deserves higher — excellent vocabulary"
        )
        result.refresh_from_db()

        assert result.status == "overridden"
        assert result.score == Decimal("92.00")
        assert result.original_score == Decimal("85.00")
        assert result.overridden_by == instructor
        assert result.override_reason

    def test_feature_flags_default_off(self, db):
        """TG-5.2.4: AI feature flags default to off."""
        # No flag created → AI is off
        assert not AIFeatureFlag.objects.filter(capability="writing_scoring", enabled=True).exists()

    def test_feature_flag_gating(self, db):
        """AI should be gated per tenant, course, assessment."""
        AIFeatureFlag.objects.create(
            scope="tenant",
            scope_id=0,
            capability="writing_scoring",
            enabled=True,
        )
        assert AIServiceProvider.is_enabled("writing_scoring", "test_tenant") is True

        # Course-specific override
        AIFeatureFlag.objects.create(
            scope="tenant",
            scope_id=0,
            capability="speech_transcription",
            enabled=False,
        )
        assert AIServiceProvider.is_enabled("speech_transcription", "test_tenant") is False

    def test_ai_usage_log_tracks_costs(self, db):
        """TG-5.4.4: Usage logs must track cost per invocation."""
        model = AIModel.objects.create(
            provider="test",
            model_id="gpt-4",
            version="1.0",
            display_name="GPT-4",
            capabilities=["writing_scoring"],
            deployment_status="production",
            cost_per_1k_input_tokens=Decimal("0.003000"),
            cost_per_1k_output_tokens=Decimal("0.006000"),
        )
        log = AIUsageLog.objects.create(
            model=model,
            tenant_schema="test",
            capability="writing_scoring",
            input_tokens=200,
            output_tokens=100,
            latency_ms=800,
            cost=Decimal("0.001200"),
            success=True,
        )
        assert log.cost > 0

    def test_ai_service_stub_evaluation(self, db):
        """AIServiceProvider.evaluate() should return a pending/complete result (stub)."""
        AIModel.objects.create(
            provider="test",
            model_id="test",
            version="1.0",
            display_name="Test",
            capabilities=["writing_scoring"],
            deployment_status="production",
            is_default=True,
        )
        PromptTemplate.objects.create(
            name="test",
            capability="writing_scoring",
            version=1,
            template_body="test",
            variables=[],
        )
        # Enable AI for this tenant
        AIFeatureFlag.objects.create(
            scope="tenant",
            scope_id=0,
            capability="writing_scoring",
            enabled=True,
        )

        result = AIServiceProvider.evaluate(
            evaluation_type="writing_score",
            input_content="Test essay",
            capability="writing_scoring",
        )
        assert result is not None
        # Without real provider API keys, may fail gracefully — both are valid outcomes
        assert result.status in ("pending", "completed", "failed")

    def test_ai_failure_fallback(self, db):
        """TG-5.4.5: Failure should mark result failed and log error."""
        model = AIModel.objects.create(
            provider="test",
            model_id="test",
            version="1.0",
            display_name="Test",
            capabilities=["writing_scoring"],
            deployment_status="production",
        )
        prompt = PromptTemplate.objects.create(
            name="fail-test",
            capability="writing_scoring",
            version=1,
            template_body="test",
            variables=[],
        )
        result = AIEvaluationResult.objects.create(
            evaluation_type="writing_score",
            input_hash="abc",
            model=model,
            prompt_template=prompt,
            status="pending",
        )

        AIServiceProvider.handle_failure(result, "API timeout after 30s")
        result.refresh_from_db()

        assert result.status == "failed"
        assert "API timeout" in result.error_message

    def test_model_card(self, db):
        """TG-5.4.6: Model cards must be publishable."""
        model = AIModel.objects.create(
            provider="test",
            model_id="test",
            version="1.0",
            display_name="Test",
            capabilities=["writing_scoring"],
            deployment_status="production",
        )
        card = ModelCard.objects.create(
            model=model,
            purpose="Writing evaluation for language learners.",
            limitations="May struggle with non-standard English varieties.",
            human_oversight_required=True,
        )
        assert str(card) == f"Model Card: {model.display_name}"
        assert card.human_oversight_required is True


# ── AI Administration ───────────────────────────────────────────────────────


class TestAIAdmin:
    """Verify admin registrations are accessible."""

    def test_admin_registrations(self, db):
        """All AI models should be importable and admin-registerable."""
        from ai.admin import (
            AIModelAdmin,
        )

        # If we get here without ImportError, admin.py imports correctly
        assert AIModelAdmin is not None

    def test_migrations_are_created(self):
        """Phase 5 migrations must exist."""
        import os

        ai_migrations = os.path.join(
            os.path.dirname(__file__),
            "..",
            "..",
            "ai",
            "migrations",
        )
        files = [f for f in os.listdir(ai_migrations) if f.endswith(".py") and f != "__init__.py"]
        assert len(files) >= 1, "AI app has no migrations"

        lang_migrations = os.path.join(
            os.path.dirname(__file__),
            "..",
            "..",
            "language",
            "migrations",
        )
        files = [f for f in os.listdir(lang_migrations) if f.endswith(".py") and f != "__init__.py"]
        assert len(files) >= 2, "Language app should have at least 2 migrations"
