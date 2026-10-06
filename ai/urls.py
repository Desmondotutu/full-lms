"""Sprint 1 API routing — AI provider registry + generic feature flags.

Phase 2 Sprint 12 adds the governance surface: the tenant's AI data-handling
policy, the provider residency matrix, a hardening preflight, and the
immutable invocation log with its report/export/verify actions.

Phase 3 Sprint 18 adds the operational surface: feature-to-provider routing,
budgets, incidents, the approval desk, the tutor, the two generators and the
model selector.
"""
from django.urls import path
from rest_framework.routers import DefaultRouter


from .api import AIProviderCredentialViewSet, FeatureFlagViewSet
from .governance_api import (
    AIDataPolicyView,
    AIInvocationLogViewSet,
    AIPreflightView,
    AIProviderResidencyView,
)
from .ops_api import (
    BudgetAlertViewSet,
    BudgetViewSet,
    DesignCourseView,
    DraftViewSet,
    FeatureRouteViewSet,
    GenerateAssessmentView,
    IncidentViewSet,
    ModelOptionsView,
    ProviderHealthView,
    StudentVisibleContentView,
    TutorAskView,
    TutorThreadListView,
    TutorTranscriptView,
)

router = DefaultRouter()
router.register(r"ai-providers", AIProviderCredentialViewSet, basename="ai-provider")
router.register(r"feature-flags", FeatureFlagViewSet, basename="feature-flag")
router.register(
    r"ai/invocations", AIInvocationLogViewSet, basename="ai-invocation",
)
# Sprint 18 — operations. `/api/ai/...` throughout, matching the routes above.
router.register(r"ai/feature-routes", FeatureRouteViewSet, basename="ai-feature-route")
router.register(r"ai/budgets", BudgetViewSet, basename="ai-budget")
router.register(r"ai/budget-alerts", BudgetAlertViewSet, basename="ai-budget-alert")
router.register(r"ai/incidents", IncidentViewSet, basename="ai-incident")
router.register(r"ai/drafts", DraftViewSet, basename="ai-draft")

urlpatterns = [
    path("ai/data-policy/", AIDataPolicyView.as_view(), name="ai-data-policy"),
    path(
        "ai/provider-residency/",
        AIProviderResidencyView.as_view(),
        name="ai-provider-residency",
    ),
    path("ai/preflight/", AIPreflightView.as_view(), name="ai-preflight"),
    # Tutor
    path("ai/tutor/ask/", TutorAskView.as_view(), name="ai-tutor-ask"),
    path("ai/tutor/threads/", TutorThreadListView.as_view(), name="ai-tutor-threads"),
    path(
        "ai/tutor/threads/<int:pk>/",
        TutorTranscriptView.as_view(),
        name="ai-tutor-thread",
    ),
    # Generators and the model selector
    path("ai/design/course/", DesignCourseView.as_view(), name="ai-design-course"),
    path(
        "ai/generate/assessment/",
        GenerateAssessmentView.as_view(),
        name="ai-generate-assessment",
    ),
    # `ai/model-options/`, NOT `ai/models/`: `language.api.urls` already
    # registers `ai/models` (the model registry) and is included *before* this
    # module, so that path belongs to it. Shadowing it would break the
    # registry — and would have done so silently, because the first include
    # wins and the 404 would not appear until someone noticed the missing one.
    path("ai/model-options/", ModelOptionsView.as_view(), name="ai-model-options"),
    # Sprint 23 — provider health + key vault status for the ops dashboard.
    path(
        "ai/provider-health/",
        ProviderHealthView.as_view(),
        name="ai-provider-health",
    ),
    path(
        "ai/content/",
        StudentVisibleContentView.as_view(),
        name="ai-student-content",
    ),
] + router.urls