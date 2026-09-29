from django.urls import path, include, re_path
from django.contrib import admin
from django.conf import settings
from django.conf.urls.static import static
from accounts.admin.tenant_admin.tenant_admin import tenant_admin_site
from academic.views import spa
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

urlpatterns = [
    path('api/', include('academic.api.urls')),
    path('api/', include('assessment.api.urls')),
    path('api/', include('language.api.urls')),
    path('api/', include('accounts.api.urls')),
    path('api/', include('communications.api.urls')),
    path('api/lti/', include('lti.lti_urls')),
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