"""URLs for the collaboration surface (Phase 4 Sprint 19).

Mounted at ``/api/collaboration/`` from ``flexicash/urls.py``. The
calendar's ICS and CalDAV endpoints sit under ``calendar/`` alongside the JSON
one so that "everything about the calendar" is one subtree to read.

The CalDAV object route takes any single dotted leaf (``flight-12.ics``), so
it is matched without a trailing slash.
"""

from django.urls import include, path
from rest_framework.routers import DefaultRouter

from collaboration import calendar_views
from collaboration.push_views import VapidPublicKeyView, WebPushSubscriptionView
from collaboration.api import (
    AgentToolView,
    ConversationViewSet,
    NotificationPreferenceView,
    PostViewSet,
    PushDeviceViewSet,
)

router = DefaultRouter()
router.register("conversations", ConversationViewSet, basename="conversation")
router.register("posts", PostViewSet, basename="post")
router.register("push/devices", PushDeviceViewSet, basename="push-device")
router.register(
    "calendar/subscriptions",
    calendar_views.CalendarSubscriptionViewSet,
    basename="calendar-subscription",
)

urlpatterns = [
    # ── unified calendar ────────────────────────────────────────────────────
    path("calendar/unified/", calendar_views.UnifiedCalendarView.as_view(),
         name="collaboration-calendar-unified"),
    path("calendar/sources/", calendar_views.CalendarSourceListView.as_view(),
         name="collaboration-calendar-sources"),
    path("calendar/unified.ics", calendar_views.UnifiedICSFeedView.as_view(),
         name="collaboration-calendar-ics"),

    # ── CalDAV collection + object resources ────────────────────────────────
    path("caldav/", calendar_views.CalDAVCollectionView.as_view(),
         name="collaboration-caldav"),
    path("caldav/<str:leaf>", calendar_views.CalDAVObjectView.as_view(),
         name="collaboration-caldav-object"),

    # ── communications suite, calendar subscriptions, push devices ─────────
    path("", include(router.urls)),

    # ── web push subscriptions (P1 item 12) ─────────────────────────────────
    path("push/vapid-public-key/", VapidPublicKeyView.as_view(),
         name="collaboration-push-vapid-public-key"),
    path("push/subscriptions/", WebPushSubscriptionView.as_view(),
         name="collaboration-push-subscriptions"),
    path("push/subscriptions/<int:pk>/", WebPushSubscriptionView.as_view(),
         name="collaboration-push-subscription-detail"),

    # ── notification preferences ────────────────────────────────────────────
    path("notification-preferences/",
         NotificationPreferenceView.as_view(),
         name="collaboration-notification-preferences"),

    # ── MCP tool surface ────────────────────────────────────────────────────
    path("agent-tools/", AgentToolView.as_view(),
         name="collaboration-agent-tools"),
]