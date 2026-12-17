from django.urls import path

from .api import (
    ConnectorListView,
    ConnectorSyncView,
    RosterImportView,
    WebhookDeliveryListView,
    WebhookDeliveryReplayView,
    WebhookIngestView,
    WebhookSubscriptionDetailView,
    WebhookSubscriptionListCreateView,
)
from .migration_views import MigrationImportView

urlpatterns = [
    path("api/connectors/", ConnectorListView.as_view(), name="connector-list"),
    path("api/migration/import/", MigrationImportView.as_view(), name="migration-import"),
    path("api/connectors/<str:system>/sync/", ConnectorSyncView.as_view(), name="connector-sync"),
    path(
        "api/connectors/<str:system>/import-roster/",
        RosterImportView.as_view(),
        name="connector-roster-import",
    ),
    path(
        "api/connectors/<str:system>/webhook/",
        WebhookIngestView.as_view(),
        name="connector-webhook",
    ),
    path(
        "api/connectors/webhooks/subscriptions/",
        WebhookSubscriptionListCreateView.as_view(),
        name="webhook-subscription-list",
    ),
    path(
        "api/connectors/webhooks/subscriptions/<int:subscription_id>/",
        WebhookSubscriptionDetailView.as_view(),
        name="webhook-subscription-detail",
    ),
    path(
        "api/connectors/webhooks/deliveries/",
        WebhookDeliveryListView.as_view(),
        name="webhook-delivery-list",
    ),
    path(
        "api/connectors/webhooks/deliveries/<int:delivery_id>/replay/",
        WebhookDeliveryReplayView.as_view(),
        name="webhook-delivery-replay",
    ),
]
