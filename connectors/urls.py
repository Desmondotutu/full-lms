from django.urls import path

from .api import (ConnectorListView, ConnectorSyncView, RosterImportView,
                  WebhookIngestView)

urlpatterns = [
    path("api/connectors/", ConnectorListView.as_view(), name="connector-list"),
    path("api/connectors/<str:system>/sync/",
         ConnectorSyncView.as_view(), name="connector-sync"),
    path("api/connectors/<str:system>/import-roster/",
         RosterImportView.as_view(), name="connector-roster-import"),
    path("api/connectors/<str:system>/webhook/",
         WebhookIngestView.as_view(), name="connector-webhook"),
]
