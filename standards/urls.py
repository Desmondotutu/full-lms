"""
URLs for the standards app (Phase 4 Sprint 20).

Mounted at ``/api/standards/`` from ``flexicash/urls.py``.

The CalDAV lesson from Sprint 19 applies to the xAPI path: the LRS is mounted
with **no trailing slash mismatch** and answers POST for a statement *and* a
batch, because ``/xapi/statements`` and ``/xapi/statements/`` are different URLs
and a client that guesses wrong gets a 404 that looks like a broken server.
"""

from django.urls import path

from standards import api, connector_api

urlpatterns = [
    # ── SCORM 1.2 / 2004 / cmi5 runtime ────────────────────────────────────
    path("scorm/runtime/", api.RuntimeView.as_view(), name="standards-scorm-runtime"),
    # ── AICC (legacy aviation CBT) ─────────────────────────────────────────
    path("aicc/runtime/", api.AiccRuntimeView.as_view(), name="standards-aicc-runtime"),
    # ── xAPI LRS ───────────────────────────────────────────────────────────
    path("xapi/statements", api.XapiStatementsView.as_view(), name="standards-xapi-statements"),
    path(
        "xapi/flight/<int:pk>/statements/",
        api.StatementBuilderView.as_view(),
        name="standards-xapi-flight-statements",
    ),
    # ── vendor connectors (Turnitin / Panopto / Drive / M365 / LTI tools) ───
    # One dispatcher rather than a route per vendor: the capability list is what
    # the adapters declare, so a new vendor adds a class and no URL here.
    path(
        "tools/",
        connector_api.ToolConnectorViewSet.as_view({"get": "list"}),
        name="standards-tools",
    ),
    path(
        "tools/registry/",
        connector_api.ToolConnectorViewSet.as_view({"get": "registry"}),
        name="standards-tools-registry",
    ),
    path(
        "tools/<str:key>/<str:capability>/",
        connector_api.ToolProxyView.as_view(),
        name="standards-tool-proxy",
    ),
]
