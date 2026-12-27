"""Single URL configuration for the whole application.

One deployment, one schema: admin surfaces, ops endpoints, the full API,
and the SPA fallback live together here (merged from the former
public_urls.py / tenant_urls.py split).

API versioning (P3 item 3 / ADR-012): the API patterns are defined once
in ``api_urlpatterns`` (relative to the API root) and mounted twice —

* ``/api/v1/`` — canonical. Namespaced as ``api-v1`` so
  ``reverse("api-v1:api-login")`` resolves to the versioned path.
* ``/api/`` — deprecated alias, kept for existing clients (absolute
  ``/api/...`` links in the SPA, LTI/SAML callbacks, calendar feeds).
  Unnamespaced, so every pre-existing ``reverse("api-login")`` etc.
  keeps resolving exactly as before, to the alias mount.

The OpenAPI schema publishes the ``/api/v1/`` paths only (see
``flexicash.api_versioning.exclude_deprecated_api_alias``).
"""
from django.urls import URLPattern, path, include, re_path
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
from connectors.urls import urlpatterns as connectors_urlpatterns
from core_platform.metrics import metrics_view
from mcp.urls import urlpatterns as mcp_urlpatterns
from core_platform.plugins import plugin_registry_view
from core_platform.system_settings_views import (
    system_settings_update_view,
    system_settings_view,
)
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView
from rest_framework.routers import DefaultRouter

# P3 item 8: prefixes are relative to the API root. These used to carry an
# ``api/`` prefix and were mounted at both ``''`` and ``api/``, which made
# every route answer at both ``/api/...`` and the double-prefixed
# ``/api/api/...``. The clean paths are the only ones now (plus their
# ``/api/v1/...`` equivalents via the versioned mount below).
phase_e_router = DefaultRouter()
phase_e_router.register(r'scorm-packages', SCORMPackageViewSet, basename='scorm-package')
phase_e_router.register(r'originality', OriginalityViewSet, basename='originality')
phase_e_router.register(r'scorm-runtime', SCORMRuntimeViewSet, basename='scorm-runtime')
phase_e_router.register(r'item-chat', ItemChatLinkViewSet, basename='item-chat')
phase_e_router.register(
    r'notification-preferences', NotificationPreferenceViewSet,
    basename='notification-preference',
)


def _relative_to_api_root(urlpatterns):
    """Rebase patterns that declare an absolute ``api/`` prefix.

    ``mcp.urls`` and ``connectors.urls`` spell their routes out in full
    (``api/mcp/``, ``api/connectors/...``) and were mounted at ``''``.
    To serve them from both API mounts without editing those modules,
    strip the leading ``api/`` so they become relative to the API root
    like every other pattern here. Patterns without the prefix (or
    resolvers) pass through unchanged.
    """
    rebased = []
    for pattern in urlpatterns:
        route = str(pattern.pattern) if isinstance(pattern, URLPattern) else ""
        if route.startswith("api/"):
            rebased.append(path(
                route[len("api/"):], pattern.callback,
                kwargs=pattern.default_args, name=pattern.name,
            ))
        else:
            rebased.append(pattern)
    return rebased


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


# ── API (relative to the API root; mounted at /api/v1/ and /api/ below) ──
api_urlpatterns = [
    # Plugin registry (ADR-004): state + navigation for the frontend
    path("plugins/", plugin_registry_view, name="plugin-registry"),

    # System Settings (D3/D5 admin configuration page)
    path("system-settings/", system_settings_view, name="system-settings"),
    path(
        "system-settings/update/", system_settings_update_view,
        name="system-settings-update",
    ),

    path('', include('academic.api.urls')),
    path('', include('assessment.api.urls')),
    # Phase 2 Sprint 7: training programs. Also carries the public QR
    # certificate verification route (certificates/verify/<code>) — it was
    # duplicated here verbatim; the aviation copy is the one kept.
    path('', include('aviation.urls')),
    path('', include('language.api.urls')),
    path('', include('accounts.api.urls')),
    path('', include('communications.api.urls')),
    path('', include('ai.urls')),  # Sprint 1: AI provider registry + feature flags
    path('operations/', include('operations.urls')),
    path('hospitality/', include('hospitality.urls')),  # Phase 6 hospitality plugin
    path('inventory/', include('inventory.urls')),      # Phase 7 inventory plugin
    path('collaboration/', include('collaboration.urls')),
    path('workflows/', include('workflow_engine.urls')),  # T-WF-06: workflow authoring API
    path('standards/', include('standards.urls')),
    # Phase 4 Sprint 21/22: MCP server & connector framework. Their
    # URLconfs declare absolute api/ prefixes; rebased to the API root.
    path('', include(_relative_to_api_root(mcp_urlpatterns))),
    path('', include(_relative_to_api_root(connectors_urlpatterns))),
    path('lti/', include('lti.lti_urls')),
    path('calendar-feed.ics', CalendarFeedICS.as_view(), name='calendar-feed-ics'),
    path('calendar-feed-token/', CalendarFeedTokenView.as_view(), name='calendar-feed-token'),
    path('activity-stream/', ActivityStreamView.as_view(), name='activity-stream'),
    path('receipts/<int:receipt_id>/pdf/', ReceiptPdfView.as_view(), name='receipt-pdf'),
    path('assessment-sections/<int:section_id>/pages/', section_pages, name='section-pages'),
    path('', include(phase_e_router.urls)),
    path('schema/', SpectacularAPIView.as_view(), name='api-schema'),
    # Swagger UI always reads the canonical (v1) schema, whichever mount
    # the docs page itself was reached through.
    path('docs/', SpectacularSwaggerView.as_view(url_name='api-v1:api-schema'), name='api-docs'),
]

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

    # ── API: canonical versioned mount + deprecated alias ─────────────
    # Same pattern list, two mounts. The alias keeps the historical
    # unnamespaced names; the canonical mount is namespaced ``api-v1``
    # so reverse() never has to guess which mount a name belongs to.
    path('api/v1/', include((api_urlpatterns, 'api'), namespace='api-v1')),
    path('api/', include(api_urlpatterns)),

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
