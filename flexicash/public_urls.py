import json
from django.urls import path, include, re_path
from django.contrib import admin
from django.conf import settings
from django.conf.urls.static import static
from django.http import JsonResponse
from django.views.generic import TemplateView
from accounts.admin.super_admin.super_admin import super_admin_site
from django.shortcuts import redirect
from core_platform.metrics import metrics_view
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView


def health_check_view(request):
    from core_platform.observability import health_check
    return JsonResponse(health_check())


# SPA fallback — serve index.html for any non-API, non-admin route
def spa(request, path=None):
    import os
    from django.http import FileResponse
    index_path = os.path.join(settings.BASE_DIR, 'staticfiles', 'react', 'index.html')
    if os.path.exists(index_path):
        return FileResponse(open(index_path, 'rb'))
    return JsonResponse({"error": "Frontend not built. Run: cd frontend && npm run build"}, status=503)


urlpatterns = [
    path("super-admin/", super_admin_site.urls),
    path("admin/", lambda request: redirect("/super-admin/")),
    path("", include("home.urls", namespace="landing")),

    # Health check endpoint (no auth required)
    path("health/", health_check_view),

    # DEC-16: Prometheus metrics endpoint (tenant-admin only)
    path("metrics/", metrics_view, name="prometheus-metrics"),

    # API routes — available on public schema for auth + tenant-scoped data
    path("api/", include("academic.api.urls")),
    path("api/", include("assessment.api.urls")),
    path("api/", include("language.api.urls")),
    path("api/", include("accounts.api.urls")),
    path("api/", include("communications.api.urls")),
    path("api/lti/", include("lti.lti_urls")),
    path("api/schema/", SpectacularAPIView.as_view(), name="api-schema"),
    path("api/docs/", SpectacularSwaggerView.as_view(url_name="api-schema"), name="api-docs"),

    # SPA catch-all — serve React app for non-API, non-admin routes
    re_path(r"^(?!api/|super-admin/|admin/|health/|metrics/|media/|static/).*$", spa),
]

if settings.DEBUG:
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
