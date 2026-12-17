from django.urls import include, path
from rest_framework.routers import DefaultRouter

from communications.api import audit_views
from communications.api.guidance_views import InAppGuidanceViewSet
from communications.api.views import NotificationViewSet, TenantFileViewSet

router = DefaultRouter()
router.register(r"notifications", NotificationViewSet, basename="notification")
router.register(r"files", TenantFileViewSet, basename="tenant-file")
router.register(r"guidance", InAppGuidanceViewSet, basename="guidance")

urlpatterns = [
    path("", include(router.urls)),
    # Sprint 3 — audit-trail viewer, tamper-evidence verification, SIEM export.
    path("audit/events/verify/", audit_views.audit_verify_view, name="api-audit-verify"),
    path("audit/events/", audit_views.audit_events_view, name="api-audit-events"),
    path("audit/export/", audit_views.audit_export_view, name="api-audit-export"),
]
