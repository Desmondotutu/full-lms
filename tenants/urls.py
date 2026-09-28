from django.urls import path
from .views import tenant_homepage, tenant_dashboard
from django.contrib.auth.views import LogoutView

app_name = 'tenant'

urlpatterns = [
    # Frontend pages are served by the React SPA catch-all in tenant_urls.py.
    # These Django template routes are kept for backwards compatibility but
    # are no longer mounted by default.
    path('', tenant_homepage, name='homepage'),
    path('dashboard/', tenant_dashboard, name='dashboard'),
    path('logout/', LogoutView.as_view(next_page='tenant:homepage'), name='logout'),
]