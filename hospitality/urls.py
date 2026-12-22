"""Hospitality API routes (mounted at /api/hospitality/)."""

from django.urls import include, path
from rest_framework.routers import DefaultRouter

from hospitality.views import (
    BookingViewSet,
    ContactViewSet,
    FrontDeskView,
    HospitalityAssetViewSet,
    HospitalitySummaryView,
    HousekeepingTaskViewSet,
    InquiryViewSet,
)

router = DefaultRouter()
router.register("contacts", ContactViewSet, basename="hospitality-contact")
router.register("inquiries", InquiryViewSet, basename="hospitality-inquiry")
router.register("assets", HospitalityAssetViewSet, basename="hospitality-asset")
router.register("bookings", BookingViewSet, basename="hospitality-booking")
router.register(
    "housekeeping-tasks",
    HousekeepingTaskViewSet,
    basename="hospitality-task",
)

urlpatterns = [
    path("", include(router.urls)),
    path("frontdesk/", FrontDeskView.as_view(), name="hospitality-frontdesk"),
    path("summary/", HospitalitySummaryView.as_view(), name="hospitality-summary"),
]
