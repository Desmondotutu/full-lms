"""
Phase 5 API views: SRS, diagnostics, analytics, AI infrastructure.

TG-5.1.4: SRS practice (decks, cards, sessions, progress)
TG-5.1.5: Diagnostics (diagnostic tests, skill profiles, recommendation rules, learning paths)
TG-5.3: Analytics (snapshots, cohorts, instructor analytics, item analysis)
TG-5.2 + TG-5.4: AI (models, prompts, evaluations, feature flags, usage, model cards)
"""

from django.db.models import Prefetch
from django.utils import timezone
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from ai.models import (
    AIEvaluationResult,
    AIFeatureFlag,
    AIModel,
    AIServiceProvider,
    AIUsageLog,
    ModelCard,
    PromptTemplate,
)
from core_platform.rbac import Permission, require_perm
from language.api.phase5_serializers import (
    AIEvaluationResultSerializer,
    AIFeatureFlagSerializer,
    # AI
    AIModelSerializer,
    AIUsageLogSerializer,
    CardItemListSerializer,
    CardItemSerializer,
    CardProgressSerializer,
    CohortPerformanceSerializer,
    DeckListSerializer,
    # SRS
    DeckSerializer,
    # Diagnostics
    DiagnosticTestSerializer,
    InstructorAnalyticsSerializer,
    ItemAnalysisSerializer,
    LearningPathListSerializer,
    LearningPathSerializer,
    MasteryCurveSerializer,
    ModelCardSerializer,
    PathStepSerializer,
    # Analytics
    PerformanceSnapshotSerializer,
    PracticeSessionSerializer,
    PromptTemplateSerializer,
    RecommendationRuleSerializer,
    ReviewLogSerializer,
    SkillProfileSerializer,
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


class DeckViewSet(viewsets.ModelViewSet):
    """Decks: CRUD + review items due today."""

    queryset = Deck.objects.prefetch_related("items")
    serializer_class = DeckSerializer

    def get_serializer_class(self):
        if self.action == "list":
            return DeckListSerializer
        return DeckSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        deck_type = self.request.query_params.get("type")
        if deck_type:
            qs = qs.filter(deck_type=deck_type, is_active=True)
        offering_id = self.request.query_params.get("course_offering_id")
        if offering_id:
            qs = qs.filter(course_offering_id=offering_id)
        return qs

    def perform_create(self, serializer):
        serializer.save(created_by=self.request.user)

    @action(detail=True, methods=["get"])
    def due_items(self, request, pk=None):
        """Items due for review today for the current student."""
        deck = self.get_object()
        today = timezone.now()
        progress = CardProgress.objects.filter(
            card__deck=deck,
            student=request.user,
            next_review_at__lte=today,
        ).select_related("card")
        return Response(CardProgressSerializer(progress, many=True).data)

    @action(detail=True, methods=["post"])
    def snapshot_mastery(self, request, pk=None):
        """(Re)compute mastery curve snapshot for this deck + student."""
        deck = self.get_object()
        snapshot = MasteryCurve.snapshot_for_student(request.user, deck)
        return Response(MasteryCurveSerializer(snapshot).data)


class CardItemViewSet(viewsets.ModelViewSet):
    """SRS card items within a deck."""

    queryset = CardItem.objects.select_related("deck")
    serializer_class = CardItemSerializer

    def get_serializer_class(self):
        if self.action == "list":
            return CardItemListSerializer
        return CardItemSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        deck_id = self.request.query_params.get("deck_id")
        if deck_id:
            qs = qs.filter(deck_id=deck_id, is_active=True)
        item_type = self.request.query_params.get("type")
        if item_type:
            qs = qs.filter(item_type=item_type)
        return qs


class PracticeSessionViewSet(viewsets.ModelViewSet):
    """Practice sessions — review logs are created under a session."""

    queryset = PracticeSession.objects.select_related("student", "deck")
    serializer_class = PracticeSessionSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        if self.request.user.role == "student":
            qs = qs.filter(student=self.request.user)
        deck_id = self.request.query_params.get("deck_id")
        if deck_id:
            qs = qs.filter(deck_id=deck_id)
        return qs

    def perform_create(self, serializer):
        serializer.save(student=self.request.user)

    @action(detail=True, methods=["post"])
    def complete(self, request, pk=None):
        """Mark session complete and record duration."""
        session = self.get_object()
        session.completed_at = timezone.now()
        session.duration_seconds = request.data.get("duration_seconds")
        session.save(update_fields=["completed_at", "duration_seconds"])
        return Response(PracticeSessionSerializer(session).data)


class CardProgressViewSet(viewsets.ReadOnlyModelViewSet):
    """Per-student SRS progress — read-only; state changes happen via review()."""

    queryset = CardProgress.objects.select_related("student", "card")
    serializer_class = CardProgressSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        if self.request.user.role == "student":
            qs = qs.filter(student=self.request.user)
        deck_id = self.request.query_params.get("deck_id")
        if deck_id:
            qs = qs.filter(card__deck_id=deck_id)
        return qs

    @action(detail=True, methods=["post"])
    def review(self, request, pk=None):
        """Submit a review for this card — applies SM-2."""
        progress = self.get_object()
        quality = request.data.get("quality")
        if quality is None:
            return Response(
                {"error": "quality (0-5) is required"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            quality = int(quality)
        except (ValueError, TypeError):
            return Response(
                {"error": "quality must be an integer 0-5"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        ease_before = progress.ease_factor
        interval_before = progress.interval

        progress.review(quality)

        ReviewLog.objects.create(
            session_id=request.data.get("session_id"),
            card=progress.card,
            student=request.user,
            quality=quality,
            response_time_ms=request.data.get("response_time_ms"),
            ease_before=ease_before,
            ease_after=progress.ease_factor,
            interval_before=interval_before,
            interval_after=progress.interval,
        )

        return Response(CardProgressSerializer(progress).data)


class ReviewLogViewSet(viewsets.ReadOnlyModelViewSet):
    """Append-only review history."""

    queryset = ReviewLog.objects.select_related("session", "card", "student")
    serializer_class = ReviewLogSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        if self.request.user.role == "student":
            qs = qs.filter(student=self.request.user)
        session_id = self.request.query_params.get("session_id")
        if session_id:
            qs = qs.filter(session_id=session_id)
        return qs


class MasteryCurveViewSet(viewsets.ReadOnlyModelViewSet):
    """Daily mastery snapshots — read-only, regenerated via Deck.snapshot_mastery."""

    queryset = MasteryCurve.objects.select_related("student", "deck")
    serializer_class = MasteryCurveSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        if self.request.user.role == "student":
            qs = qs.filter(student=self.request.user)
        deck_id = self.request.query_params.get("deck_id")
        if deck_id:
            qs = qs.filter(deck_id=deck_id)
        return qs.order_by("-snapshot_date")


# ═══════════════════════════════════════════════════════════════════════════════
# TG-5.1.5: Diagnostic Assessments & Recommendation Engine
# ═══════════════════════════════════════════════════════════════════════════════


class DiagnosticTestViewSet(viewsets.ModelViewSet):
    """Diagnostic test configurations."""

    queryset = DiagnosticTest.objects.select_related("language_test")
    serializer_class = DiagnosticTestSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        test_id = self.request.query_params.get("language_test_id")
        if test_id:
            qs = qs.filter(language_test_id=test_id)
        return qs


class SkillProfileViewSet(viewsets.ReadOnlyModelViewSet):
    """Generated skill profiles — read-only."""

    queryset = SkillProfile.objects.select_related("student", "source_test")
    serializer_class = SkillProfileSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        if self.request.user.role == "student":
            qs = qs.filter(student=self.request.user)
        return qs

    @action(detail=True, methods=["post"])
    def generate_path(self, request, pk=None):
        """Generate a learning path from this skill profile."""
        profile = self.get_object()
        path = PathStep.generate_path(profile)
        return Response(
            LearningPathSerializer(path).data,
            status=status.HTTP_201_CREATED,
        )


class RecommendationRuleViewSet(viewsets.ModelViewSet):
    """Recommendation engine rules."""

    queryset = RecommendationRule.objects.all()
    serializer_class = RecommendationRuleSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        if self.request.query_params.get("active_only"):
            qs = qs.filter(is_active=True)
        return qs


class LearningPathViewSet(viewsets.ReadOnlyModelViewSet):
    """Generated learning paths — read-only."""

    queryset = LearningPath.objects.select_related("student", "source_profile").prefetch_related(
        Prefetch("steps", queryset=PathStep.objects.order_by("step_number")),
    )
    serializer_class = LearningPathSerializer

    def get_serializer_class(self):
        if self.action == "list":
            return LearningPathListSerializer
        return LearningPathSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        if self.request.user.role == "student":
            qs = qs.filter(student=self.request.user)
        return qs


class PathStepViewSet(viewsets.ModelViewSet):
    """Individual path steps — status updates by client on completion."""

    queryset = PathStep.objects.select_related("path")
    serializer_class = PathStepSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        path_id = self.request.query_params.get("path_id")
        if path_id:
            qs = qs.filter(path_id=path_id)
        return qs


# ═══════════════════════════════════════════════════════════════════════════════
# TG-5.3: Analytics Engine
# ═══════════════════════════════════════════════════════════════════════════════


class PerformanceSnapshotViewSet(viewsets.ReadOnlyModelViewSet):
    """Student performance snapshots — read-only (regenerated via Celery beat)."""

    queryset = PerformanceSnapshot.objects.select_related("student", "language_test")
    serializer_class = PerformanceSnapshotSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        if self.request.user.role == "student":
            qs = qs.filter(student=self.request.user)
        test_id = self.request.query_params.get("language_test_id")
        if test_id:
            qs = qs.filter(language_test_id=test_id)
        return qs.order_by("-snapshot_date")

    @action(detail=False, methods=["post"])
    @require_perm(Permission.ASSESSMENT_GRADE)
    def regenerate(self, request):
        """Manually regenerate snapshot for a student+test pair."""
        student_id = request.data.get("student_id")
        test_id = request.data.get("language_test_id")
        if not student_id or not test_id:
            return Response(
                {"error": "student_id and language_test_id are required"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        from accounts.models import CustomUser
        from language.models import LanguageTest

        try:
            student = CustomUser.objects.get(id=student_id)
            test = LanguageTest.objects.get(id=test_id)
        except (CustomUser.DoesNotExist, LanguageTest.DoesNotExist) as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

        snapshot = PerformanceSnapshot.compute_for_student(student, test)
        if snapshot is None:
            return Response(
                {"error": "No completed attempts found"},
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response(PerformanceSnapshotSerializer(snapshot).data)


class CohortPerformanceViewSet(viewsets.ReadOnlyModelViewSet):
    """Cohort-level performance snapshots."""

    queryset = CohortPerformance.objects.select_related("course_offering", "language_test")
    serializer_class = CohortPerformanceSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        offering_id = self.request.query_params.get("course_offering_id")
        if offering_id:
            qs = qs.filter(course_offering_id=offering_id)
        return qs.order_by("-snapshot_date")


class InstructorAnalyticsViewSet(viewsets.ReadOnlyModelViewSet):
    """Instructor-facing analytics."""

    queryset = InstructorAnalytics.objects.select_related("instructor", "course_offering")
    serializer_class = InstructorAnalyticsSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        if self.request.user.role == "instructor":
            qs = qs.filter(instructor=self.request.user)
        offering_id = self.request.query_params.get("course_offering_id")
        if offering_id:
            qs = qs.filter(course_offering_id=offering_id)
        return qs.order_by("-snapshot_date")


class ItemAnalysisViewSet(viewsets.ReadOnlyModelViewSet):
    """Assessment item-level analysis."""

    queryset = ItemAnalysis.objects.select_related("question_version", "assessment")
    serializer_class = ItemAnalysisSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        assessment_id = self.request.query_params.get("assessment_id")
        if assessment_id:
            qs = qs.filter(assessment_id=assessment_id)
        return qs.order_by("-snapshot_date")


# ═══════════════════════════════════════════════════════════════════════════════
# TG-5.2 + TG-5.4: AI Infrastructure
# ═══════════════════════════════════════════════════════════════════════════════


class AIModelViewSet(viewsets.ReadOnlyModelViewSet):
    """Registered AI models — read-only (managed via admin or migrations)."""

    queryset = AIModel.objects.all()
    serializer_class = AIModelSerializer


class PromptTemplateViewSet(viewsets.ModelViewSet):
    """Prompt template registry."""

    queryset = PromptTemplate.objects.select_related("created_by")
    serializer_class = PromptTemplateSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        capability = self.request.query_params.get("capability")
        if capability:
            qs = qs.filter(capability=capability, is_active=True)
        return qs

    def perform_create(self, serializer):
        serializer.save(created_by=self.request.user)


class AIEvaluationResultViewSet(viewsets.ReadOnlyModelViewSet):
    """AI evaluation results — read-only; evaluations are created via AIServiceProvider."""

    queryset = AIEvaluationResult.objects.select_related(
        "model",
        "prompt_template",
        "overridden_by",
    )
    serializer_class = AIEvaluationResultSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        eval_type = self.request.query_params.get("evaluation_type")
        if eval_type:
            qs = qs.filter(evaluation_type=eval_type)
        attempt_answer_id = self.request.query_params.get("attempt_answer_id")
        if attempt_answer_id:
            qs = qs.filter(attempt_answer_id=attempt_answer_id)
        return qs

    @action(detail=True, methods=["post"])
    @require_perm(Permission.ASSESSMENT_GRADE)
    def override(self, request, pk=None):
        """Instructor overrides the AI score (QA-GATE-5.2)."""
        result = self.get_object()
        new_score = request.data.get("score")
        reason = request.data.get("reason", "")

        if new_score is None:
            return Response(
                {"error": "score is required"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        from decimal import Decimal

        result.override(request.user, Decimal(str(new_score)), reason)
        return Response(AIEvaluationResultSerializer(result).data)

    @action(detail=False, methods=["post"])
    def request_evaluation(self, request):
        """Request an AI evaluation for a writing sample or speech transcript."""
        evaluation_type = request.data.get("evaluation_type")
        input_content = request.data.get("input_content")
        capability = request.data.get("capability")

        if not all([evaluation_type, input_content, capability]):
            return Response(
                {"error": "evaluation_type, input_content, and capability are required"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        result = AIServiceProvider.evaluate(
            evaluation_type=evaluation_type,
            input_content=input_content,
            capability=capability,
            context=request.data.get("context"),
        )
        return Response(
            AIEvaluationResultSerializer(result).data,
            status=status.HTTP_201_CREATED,
        )


class AIFeatureFlagViewSet(viewsets.ModelViewSet):
    """AI feature flags — gating per tenant, course, or assessment."""

    queryset = AIFeatureFlag.objects.select_related("changed_by")
    serializer_class = AIFeatureFlagSerializer

    def perform_create(self, serializer):
        serializer.save(changed_by=self.request.user)

    def perform_update(self, serializer):
        serializer.save(changed_by=self.request.user)

    @action(detail=False, methods=["get"])
    def check(self, request):
        """Check if a capability is enabled for the given scope."""
        capability = request.query_params.get("capability")
        tenant = request.query_params.get("tenant", "public")
        if not capability:
            return Response(
                {"error": "capability query param is required"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        enabled = AIServiceProvider.is_enabled(capability, tenant)
        return Response({"capability": capability, "enabled": enabled})


class AIUsageLogViewSet(viewsets.ReadOnlyModelViewSet):
    """AI usage log — append-only cost/latency tracking."""

    queryset = AIUsageLog.objects.select_related("model", "evaluation_result")
    serializer_class = AIUsageLogSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        capability = self.request.query_params.get("capability")
        if capability:
            qs = qs.filter(capability=capability)
        return qs


class ModelCardViewSet(viewsets.ReadOnlyModelViewSet):
    """Published model cards."""

    queryset = ModelCard.objects.select_related("model")
    serializer_class = ModelCardSerializer
