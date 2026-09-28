from django.urls import path, include
from rest_framework.routers import DefaultRouter
from communications.api.views import NotificationViewSet, TenantFileViewSet

router = DefaultRouter()
router.register(r"notifications", NotificationViewSet, basename="notification")
router.register(r"files", TenantFileViewSet, basename="tenant-file")

urlpatterns = [
    path("", include(router.urls)),
]
