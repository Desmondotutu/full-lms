"""
Language Test Framework API routes — TG-3.4 + Phase 5 (SRS, diagnostics, analytics, AI).
"""

from django.urls import path
from rest_framework.routers import DefaultRouter

from .audio_views import audio_chunk_finalize, audio_chunk_status, audio_chunk_upload
from .phase5_views import (
    AIEvaluationResultViewSet,
    AIFeatureFlagViewSet,
    AIModelViewSet,
    AIUsageLogViewSet,
    CardItemViewSet,
    CardProgressViewSet,
    CohortPerformanceViewSet,
    DeckViewSet,
    DiagnosticTestViewSet,
    InstructorAnalyticsViewSet,
    ItemAnalysisViewSet,
    LearningPathViewSet,
    MasteryCurveViewSet,
    ModelCardViewSet,
    PathStepViewSet,
    PerformanceSnapshotViewSet,
    PracticeSessionViewSet,
    PromptTemplateViewSet,
    RecommendationRuleViewSet,
    ReviewLogViewSet,
    SkillProfileViewSet,
)
from .views import (
    CEFRMappingViewSet,
    LanguageTestAttemptViewSet,
    LanguageTestReportViewSet,
    LanguageTestSectionViewSet,
    LanguageTestViewSet,
    ScoreConversionTableViewSet,
    SpeakingAudioRecordingViewSet,
)

router = DefaultRouter()
# TG-3.4: Language test framework
router.register(r"language-tests", LanguageTestViewSet, basename="language-test")
router.register(r"language-sections", LanguageTestSectionViewSet, basename="language-section")
router.register(r"cefr-mappings", CEFRMappingViewSet, basename="cefr-mapping")
router.register(r"score-conversions", ScoreConversionTableViewSet, basename="score-conversion")
router.register(r"language-attempts", LanguageTestAttemptViewSet, basename="language-attempt")
router.register(r"audio-recordings", SpeakingAudioRecordingViewSet, basename="audio-recording")
router.register(r"language-reports", LanguageTestReportViewSet, basename="language-report")

# TG-5.1.4: SRS practice engine
router.register(r"srs/decks", DeckViewSet, basename="srs-deck")
router.register(r"srs/cards", CardItemViewSet, basename="srs-card")
router.register(r"srs/sessions", PracticeSessionViewSet, basename="srs-session")
router.register(r"srs/progress", CardProgressViewSet, basename="srs-progress")
router.register(r"srs/reviews", ReviewLogViewSet, basename="srs-review")
router.register(r"srs/mastery", MasteryCurveViewSet, basename="srs-mastery")

# TG-5.1.5: Diagnostic assessments & recommendation engine
router.register(r"diagnostics/tests", DiagnosticTestViewSet, basename="diagnostic-test")
router.register(r"diagnostics/profiles", SkillProfileViewSet, basename="skill-profile")
router.register(r"diagnostics/rules", RecommendationRuleViewSet, basename="recommendation-rule")
router.register(r"diagnostics/paths", LearningPathViewSet, basename="learning-path")
router.register(r"diagnostics/steps", PathStepViewSet, basename="path-step")

# TG-5.3: Analytics engine
router.register(r"analytics/snapshots", PerformanceSnapshotViewSet, basename="performance-snapshot")
router.register(r"analytics/cohorts", CohortPerformanceViewSet, basename="cohort-performance")
router.register(
    r"analytics/instructor", InstructorAnalyticsViewSet, basename="instructor-analytics"
)
router.register(r"analytics/items", ItemAnalysisViewSet, basename="item-analysis")

# TG-5.2 + TG-5.4: AI infrastructure
router.register(r"ai/models", AIModelViewSet, basename="ai-model")
router.register(r"ai/prompts", PromptTemplateViewSet, basename="ai-prompt")
router.register(r"ai/evaluations", AIEvaluationResultViewSet, basename="ai-evaluation")
router.register(r"ai/feature-flags", AIFeatureFlagViewSet, basename="ai-feature-flag")
router.register(r"ai/usage", AIUsageLogViewSet, basename="ai-usage")
router.register(r"ai/model-cards", ModelCardViewSet, basename="model-card")

urlpatterns = router.urls
# TG-5.1.1: Chunked audio upload endpoints (function-based, not ViewSets)
urlpatterns += [
    path("audio/chunk/", audio_chunk_upload, name="audio-chunk-upload"),
    path("audio/finalize/", audio_chunk_finalize, name="audio-chunk-finalize"),
    path("audio/status/<str:upload_id>/", audio_chunk_status, name="audio-chunk-status"),
]
