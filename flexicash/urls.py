"""Single URL configuration for the whole application.

One deployment, one schema: admin surfaces, ops endpoints, the full API,
and the SPA fallback live together here (merged from the former
public_urls.py / tenant_urls.py split).
"""
from django.urls import path, include, re_path
from django.conf import settings
from django.conf.urls.static import static
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect

from accounts.admin.institution_admin.institution_admin import institution_admin_site
from accounts.admin.super_admin.super_admin import super_admin_site
from academic.views import spa
from academic.api.originality_views import OriginalityViewSet
from academic.api.phase_e_views import (
    ActivityStreamView,
    CalendarFeedICS,
    CalendarFeedTokenView,
    ReceiptPdfView,
    SCORMPackageViewSet,
)
from academic.api.phase_f_views import (
    ItemChatLinkViewSet,
    NotificationPreferenceViewSet,
    SCORMRuntimeViewSet,
)
from assessment.api.page_break_views import section_pages
from aviation.certificate_views import public_verify
from core_platform.metrics import metrics_view
from core_platform.plugins import plugin_registry_view
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView
from rest_framework.routers import DefaultRouter

phase_e_router = DefaultRouter()
phase_e_router.register(r'api/scorm-packages', SCORMPackageViewSet, basename='scorm-package')
phase_e_router.register(r'api/originality', OriginalityViewSet, basename='originality')
phase_e_router.register(r'api/scorm-runtime', SCORMRuntimeViewSet, basename='scorm-runtime')
phase_e_router.register(r'api/item-chat', ItemChatLinkViewSet, basename='item-chat')
phase_e_router.register(
    r'api/notification-preferences', NotificationPreferenceViewSet,
    basename='notification-preference',
)


def health_check_view(request):
    from core_platform.observability import health_check
    return JsonResponse(health_check())


def service_worker_view(request):
    """Serve the Web Push service worker at the root (P1 F5).

    The Vite build emits it under staticfiles/react/, whose scope would
    not cover the app; a root /sw.js route gives it scope '/'.
    """
    from pathlib import Path

    for candidate in (
        Path(settings.BASE_DIR) / "staticfiles" / "react" / "sw.js",
        Path(settings.BASE_DIR) / "frontend" / "public" / "sw.js",
    ):
        if candidate.is_file():
            response = HttpResponse(
                candidate.read_bytes(), content_type="application/javascript",
            )
            response["Service-Worker-Allowed"] = "/"
            response["Cache-Control"] = "no-cache"
            return response
    return HttpResponse("// service worker not built", content_type="application/javascript")


def liveness_view(request):
    # No database, cache or broker call: a liveness probe only asks whether the
    # process answers. `/health/` does those checks and can take minutes.
    return JsonResponse({"status": "ok"})


urlpatterns = [
    # ── Admin surfaces ────────────────────────────────────────────────
    path("super-admin/", super_admin_site.urls),
    path("admin/", lambda request: redirect("/super-admin/")),
    path("institution-admin/", institution_admin_site.urls),

    # ── Ops endpoints ─────────────────────────────────────────────────
    path("health/", health_check_view),
    path("healthz/", liveness_view),
    # DEC-16: Prometheus metrics endpoint
    path("metrics/", metrics_view, name="prometheus-metrics"),
    path("sw.js", service_worker_view, name="service-worker"),

    # ── Plugin registry (ADR-004): state + navigation for the frontend ─
    path("api/plugins/", plugin_registry_view, name="plugin-registry"),

    # ── API ───────────────────────────────────────────────────────────
    path('api/', include('academic.api.urls')),
    path('api/', include('assessment.api.urls')),
    path('api/', include('aviation.urls')),  # Phase 2 Sprint 7: training programs
    # Phase 3 Sprint 16: public QR verification — AllowAny, no session; returns
    # only holder/course/issuer/status.
    path('api/certificates/verify/<str:code>', public_verify, name='certificate-verify'),
    path('api/', include('language.api.urls')),
    path('api/', include('accounts.api.urls')),
    path('api/', include('communications.api.urls')),
    path('api/', include('ai.urls')),  # Sprint 1: AI provider registry + feature flags
    path('api/operations/', include('operations.urls')),
    path('api/hospitality/', include('hospitality.urls')),  # Phase 6 hospitality plugin
    path('api/inventory/', include('inventory.urls')),      # Phase 7 inventory plugin
    path('api/collaboration/', include('collaboration.urls')),
    path('api/workflows/', include('workflow_engine.urls')),  # T-WF-06: workflow authoring API
    path('api/standards/', include('standards.urls')),
    path('', include('mcp.urls')),  # Phase 4 Sprint 21: MCP server & agent exposure
    path('', include('connectors.urls')),  # Phase 4 Sprint 22: connector framework
    path('api/lti/', include('lti.lti_urls')),
    path('api/calendar-feed.ics', CalendarFeedICS.as_view(), name='calendar-feed-ics'),
    path('api/calendar-feed-token/', CalendarFeedTokenView.as_view(), name='calendar-feed-token'),
    path('api/activity-stream/', ActivityStreamView.as_view(), name='activity-stream'),
    path('api/receipts/<int:receipt_id>/pdf/', ReceiptPdfView.as_view(), name='receipt-pdf'),
    path('api/assessment-sections/<int:section_id>/pages/', section_pages, name='section-pages'),
    path('', include(phase_e_router.urls)),
    path('api/', include(phase_e_router.urls)),
    path('api/schema/', SpectacularAPIView.as_view(), name='api-schema'),
    path('api/docs/', SpectacularSwaggerView.as_view(url_name='api-schema'), name='api-docs'),

    # ── Landing (Django-rendered marketing pages) ─────────────────────
    path("", include("home.urls", namespace="landing")),
]

# Serve the built React SPA from Django only in production mode.
# In dev (VITE_DEV=True), the Vite server on port 3000 handles the frontend
# and proxies /api/* to Django on port 8000.
if not getattr(settings, 'VITE_DEV', False):
    urlpatterns.append(
        re_path(
            r'^(?!api/|super-admin/|institution-admin/|admin/|health/|metrics/|media/|static/).*$',
            spa, name='spa',
        ),
    )
if settings.DEBUG:
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
