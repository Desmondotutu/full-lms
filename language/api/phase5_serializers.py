"""
Phase 5 serializers: SRS practice engine, diagnostic assessments, analytics, AI.

TG-5.1.4: SRS (Decks, CardItems, PracticeSessions, CardProgress, ReviewLogs, MasteryCurves)
TG-5.1.5: Diagnostics (DiagnosticTests, SkillProfiles, RecommendationRules, LearningPaths, PathSteps)
TG-5.3: Analytics (PerformanceSnapshots, CohortPerformance, InstructorAnalytics, ItemAnalysis)
TG-5.2 + TG-5.4: AI (AIModels, PromptTemplates, AIEvaluationResults, AIFeatureFlags, AIUsageLogs, ModelCards)
"""

from rest_framework import serializers

from ai.models import (
    AIEvaluationResult,
    AIFeatureFlag,
    AIModel,
    AIUsageLog,
    ModelCard,
    PromptTemplate,
)
from language.models import (
    CardItem,
    CardProgress,
    CohortPerformance,
    Deck,
    DiagnosticTest,
    InstructorAnalytics,
    ItemAnalysis,
    LearningPath,
    MasteryCurve,
    PathStep,
    PerformanceSnapshot,
    PracticeSession,
    RecommendationRule,
    ReviewLog,
    SkillProfile,
)

# ═══════════════════════════════════════════════════════════════════════════════
# TG-5.1.4: SRS Practice Engine
# ═══════════════════════════════════════════════════════════════════════════════


class CardItemSerializer(serializers.ModelSerializer):
    class Meta:
        model = CardItem
        fields = [
            "id",
            "deck",
            "item_type",
            "content",
            "tags",
            "difficulty",
            "sort_order",
            "is_active",
            "created_at",
        ]
        read_only_fields = ["id", "created_at"]


class CardItemListSerializer(serializers.ModelSerializer):
    class Meta:
        model = CardItem
        fields = ["id", "deck", "item_type", "difficulty", "sort_order", "is_active"]


class DeckListSerializer(serializers.ModelSerializer):
    item_count = serializers.ReadOnlyField()

    class Meta:
        model = Deck
        fields = [
            "id",
            "title",
            "deck_type",
            "language",
            "target_cefr",
            "item_count",
            "is_active",
            "created_at",
        ]
        read_only_fields = ["id", "created_at"]


class DeckSerializer(serializers.ModelSerializer):
    items = CardItemSerializer(many=True, read_only=True)
    item_count = serializers.ReadOnlyField()

    class Meta:
        model = Deck
        fields = [
            "id",
            "title",
            "description",
            "deck_type",
            "language",
            "course_offering",
            "language_test",
            "target_cefr",
            "is_auto_generated",
            "is_active",
            "created_by",
            "items",
            "item_count",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_by", "created_at", "updated_at"]


class PracticeSessionSerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(source="student.get_full_name", read_only=True)
    deck_title = serializers.CharField(source="deck.title", read_only=True)

    class Meta:
        model = PracticeSession
        fields = [
            "id",
            "student",
            "student_name",
            "deck",
            "deck_title",
            "started_at",
            "completed_at",
            "items_reviewed",
            "items_correct",
            "average_quality",
            "duration_seconds",
        ]
        read_only_fields = ["id", "started_at"]


class CardProgressSerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(source="student.get_full_name", read_only=True)

    class Meta:
        model = CardProgress
        fields = [
            "id",
            "student",
            "student_name",
            "card",
            "ease_factor",
            "interval",
            "repetitions",
            "next_review_at",
            "last_reviewed_at",
            "consecutive_correct",
            "total_reviews",
            "total_correct",
            "is_mastered",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]


class ReviewLogSerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(source="student.get_full_name", read_only=True)

    class Meta:
        model = ReviewLog
        fields = [
            "id",
            "session",
            "card",
            "student",
            "student_name",
            "quality",
            "response_time_ms",
            "ease_before",
            "ease_after",
            "interval_before",
            "interval_after",
            "created_at",
        ]
        read_only_fields = ["id", "created_at"]


class MasteryCurveSerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(source="student.get_full_name", read_only=True)
    deck_title = serializers.CharField(source="deck.title", read_only=True)

    class Meta:
        model = MasteryCurve
        fields = [
            "id",
            "student",
            "student_name",
            "deck",
            "deck_title",
            "snapshot_date",
            "items_seen",
            "items_mastered",
            "items_due_today",
            "average_ease",
            "average_quality",
            "streak_days",
        ]
        read_only_fields = ["id"]


# ═══════════════════════════════════════════════════════════════════════════════
# TG-5.1.5: Diagnostic Assessments & Recommendation Engine
# ═══════════════════════════════════════════════════════════════════════════════


class DiagnosticTestSerializer(serializers.ModelSerializer):
    test_title = serializers.CharField(source="language_test.title", read_only=True)

    class Meta:
        model = DiagnosticTest
        fields = [
            "id",
            "language_test",
            "test_title",
            "auto_generate_profile",
            "min_questions_per_skill",
            "weak_threshold_pct",
            "strong_threshold_pct",
            "created_at",
        ]
        read_only_fields = ["id", "created_at"]


class SkillProfileSerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(source="student.get_full_name", read_only=True)

    class Meta:
        model = SkillProfile
        fields = [
            "id",
            "student",
            "student_name",
            "language",
            "skills",
            "primary_weakness",
            "secondary_weakness",
            "recommended_focus",
            "generated_at",
            "source_test",
        ]
        read_only_fields = ["id", "generated_at"]


class RecommendationRuleSerializer(serializers.ModelSerializer):
    class Meta:
        model = RecommendationRule
        fields = [
            "id",
            "name",
            "description",
            "condition",
            "action",
            "action_params",
            "priority",
            "is_active",
            "created_at",
        ]
        read_only_fields = ["id", "created_at"]


class PathStepSerializer(serializers.ModelSerializer):
    class Meta:
        model = PathStep
        fields = [
            "id",
            "path",
            "step_number",
            "title",
            "description",
            "target_skill",
            "prerequisites",
            "decks",
            "completion_criteria",
            "status",
            "completed_at",
            "created_at",
        ]
        read_only_fields = ["id", "completed_at", "created_at"]


class LearningPathListSerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(source="student.get_full_name", read_only=True)
    step_count = serializers.SerializerMethodField()

    class Meta:
        model = LearningPath
        fields = [
            "id",
            "student",
            "student_name",
            "language",
            "title",
            "status",
            "step_count",
            "started_at",
            "completed_at",
            "created_at",
        ]
        read_only_fields = ["id", "started_at", "created_at"]

    def get_step_count(self, obj) -> int:
        return obj.steps.count()


class LearningPathSerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(source="student.get_full_name", read_only=True)
    steps = PathStepSerializer(many=True, read_only=True)

    class Meta:
        model = LearningPath
        fields = [
            "id",
            "student",
            "student_name",
            "language",
            "title",
            "description",
            "source_profile",
            "status",
            "steps",
            "started_at",
            "completed_at",
            "created_at",
        ]
        read_only_fields = ["id", "started_at", "completed_at", "created_at"]


# ═══════════════════════════════════════════════════════════════════════════════
# TG-5.3: Analytics Engine
# ═══════════════════════════════════════════════════════════════════════════════


class PerformanceSnapshotSerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(source="student.get_full_name", read_only=True)
    test_title = serializers.CharField(source="language_test.title", read_only=True)

    class Meta:
        model = PerformanceSnapshot
        fields = [
            "id",
            "student",
            "student_name",
            "language_test",
            "test_title",
            "snapshot_date",
            "overall_cefr",
            "overall_score_pct",
            "skill_scores",
            "cefr_change",
            "score_change_pct",
            "attempt_count",
            "average_score",
            "best_score",
            "total_time_minutes",
            "created_at",
        ]
        read_only_fields = ["id", "created_at"]


class CohortPerformanceSerializer(serializers.ModelSerializer):
    offering_name = serializers.CharField(source="course_offering.__str__", read_only=True)

    class Meta:
        model = CohortPerformance
        fields = [
            "id",
            "course_offering",
            "offering_name",
            "language_test",
            "snapshot_date",
            "student_count",
            "completed_count",
            "average_score_pct",
            "median_score_pct",
            "std_dev_score",
            "min_score_pct",
            "max_score_pct",
            "cefr_distribution",
            "skill_averages",
            "pass_rate_pct",
            "created_at",
        ]
        read_only_fields = ["id", "created_at"]


class InstructorAnalyticsSerializer(serializers.ModelSerializer):
    instructor_name = serializers.CharField(source="instructor.get_full_name", read_only=True)

    class Meta:
        model = InstructorAnalytics
        fields = [
            "id",
            "instructor",
            "instructor_name",
            "course_offering",
            "snapshot_date",
            "active_students",
            "average_attendance_pct",
            "assessments_created",
            "average_completion_rate_pct",
            "average_turnaround_hours",
            "struggling_students",
            "at_risk_count",
            "created_at",
        ]
        read_only_fields = ["id", "created_at"]


class ItemAnalysisSerializer(serializers.ModelSerializer):
    class Meta:
        model = ItemAnalysis
        fields = [
            "id",
            "question_version",
            "assessment",
            "snapshot_date",
            "total_attempts",
            "attempts_answered",
            "difficulty_index",
            "discrimination_index",
            "distractor_distribution",
            "point_biserial",
            "average_time_seconds",
            "created_at",
        ]
        read_only_fields = ["id", "created_at"]


# ═══════════════════════════════════════════════════════════════════════════════
# TG-5.2 + TG-5.4: AI Infrastructure
# ═══════════════════════════════════════════════════════════════════════════════


class AIModelSerializer(serializers.ModelSerializer):
    class Meta:
        model = AIModel
        fields = [
            "id",
            "provider",
            "model_id",
            "display_name",
            "version",
            "capabilities",
            "deployment_status",
            "cost_per_1k_input_tokens",
            "cost_per_1k_output_tokens",
            "average_latency_ms",
            "p95_latency_ms",
            "release_notes",
            "model_card_url",
            "is_default",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]


class PromptTemplateSerializer(serializers.ModelSerializer):
    created_by_name = serializers.CharField(
        source="created_by.get_full_name",
        read_only=True,
    )

    class Meta:
        model = PromptTemplate
        fields = [
            "id",
            "name",
            "description",
            "capability",
            "template_body",
            "variables",
            "version",
            "is_active",
            "created_by",
            "created_by_name",
            "created_at",
        ]
        read_only_fields = ["id", "version", "created_at"]


class AIEvaluationResultSerializer(serializers.ModelSerializer):
    model_display = serializers.CharField(source="model.display_name", read_only=True)
    prompt_name = serializers.CharField(source="prompt_template.name", read_only=True)
    overridden_by_name = serializers.CharField(
        source="overridden_by.get_full_name",
        read_only=True,
    )

    class Meta:
        model = AIEvaluationResult
        fields = [
            "id",
            "evaluation_type",
            "attempt_answer",
            "language_attempt",
            "input_hash",
            "input_length",
            "score",
            "per_criterion_scores",
            "feedback_text",
            "analysis_data",
            "model",
            "model_display",
            "prompt_template",
            "prompt_name",
            "rubric_version",
            "confidence_score",
            "confidence_threshold_met",
            "latency_ms",
            "input_tokens",
            "output_tokens",
            "cost_estimate",
            "request_id",
            "prompt_hash",
            "output_hash",
            "status",
            "error_message",
            "overridden_by",
            "overridden_by_name",
            "overridden_at",
            "override_reason",
            "original_score",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]


class AIFeatureFlagSerializer(serializers.ModelSerializer):
    changed_by_name = serializers.CharField(
        source="changed_by.get_full_name",
        read_only=True,
    )

    class Meta:
        model = AIFeatureFlag
        fields = [
            "id",
            "scope",
            "scope_id",
            "capability",
            "enabled",
            "changed_by",
            "changed_by_name",
            "changed_at",
            "reason",
        ]
        read_only_fields = ["id", "changed_at"]


class AIUsageLogSerializer(serializers.ModelSerializer):
    model_display = serializers.CharField(source="model.display_name", read_only=True)

    class Meta:
        model = AIUsageLog
        fields = [
            "id",
            "model",
            "model_display",
            "evaluation_result",
            "tenant_schema",
            "capability",
            "input_tokens",
            "output_tokens",
            "latency_ms",
            "cost",
            "success",
            "error_type",
            "cached",
            "created_at",
        ]
        read_only_fields = ["id", "created_at"]


class ModelCardSerializer(serializers.ModelSerializer):
    model_display = serializers.CharField(source="model.display_name", read_only=True)

    class Meta:
        model = ModelCard
        fields = [
            "id",
            "model",
            "model_display",
            "purpose",
            "training_data_summary",
            "evaluation_results",
            "limitations",
            "bias_analysis",
            "appropriate_use_cases",
            "human_oversight_required",
            "reviewed_by_legal",
            "reviewed_by_privacy",
            "published_at",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "published_at", "created_at", "updated_at"]
