from django.urls import path, include, re_path
from django.contrib import admin
from django.conf import settings
from django.conf.urls.static import static
from accounts.admin.tenant_admin.tenant_admin import tenant_admin_site
from academic.views import spa
from academic.api.phase_e_views import (
    ActivityStreamView,
    CalendarFeedICS,
    CalendarFeedTokenView,
    OriginalityViewSet,
    ReceiptPdfView,
    SCORMPackageViewSet,
)
from academic.api.phase_f_views import (
    ItemChatLinkViewSet,
    NotificationPreferenceViewSet,
    SCORMRuntimeViewSet,
)
from assessment.api.page_break_views import section_pages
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

urlpatterns = [
    path('api/', include('academic.api.urls')),
    path('api/', include('assessment.api.urls')),
    path('api/', include('language.api.urls')),
    path('api/', include('accounts.api.urls')),
    path('api/', include('communications.api.urls')),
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
    path('tenant-admin/', tenant_admin_site.urls),
]

# Serve the built React SPA from Django only in production mode.
# In dev (VITE_DEV=True), the Vite server on port 3000 handles the frontend
# and proxies /api/* to Django on port 8000.
if not getattr(settings, 'VITE_DEV', False):
    urlpatterns.append(
        re_path(r'^(?!api/|tenant-admin/|media/|static/).*$', spa, name='spa'),
    )
if settings.DEBUG:
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)