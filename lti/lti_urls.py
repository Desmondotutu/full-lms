"""LTI 1.3 platform URL routes (tenant + public schemas)."""

from django.urls import path
from rest_framework.routers import DefaultRouter

from . import api_views, live_views

# Live classroom (Sprint 17). A router rather than hand-written paths: the
# session has seven actions and hand-written urls drift out of step with the
# viewset's action names immediately.
_live_router = DefaultRouter()
_live_router.register("live-sessions", live_views.LiveSessionViewSet, basename="live-session")
_live_router.register("live-providers", live_views.LiveProviderViewSet, basename="live-provider")

urlpatterns = [
    *_live_router.urls,
    # Platform ↔ tool protocol endpoints (JWT-authenticated, csrf-exempt)
    path("login/", api_views.login_initiation_view, name="lti-login-initiation"),
    path("launch/", api_views.launch_view, name="lti-launch"),
    path("jwks.json", api_views.jwks_view, name="lti-jwks"),
    path("oidc/state/", api_views.oidc_state_view, name="lti-oidc-state"),
    path(
        "deep-linking/return/<str:deployment_id>/",
        api_views.deep_linking_return_view,
        name="lti-dl-return",
    ),
    path("token/", api_views.token_view, name="lti-token"),
    # Services
    path(
        "ags/lineitems/<str:deployment_id>/", api_views.ags_lineitems_view, name="lti-ags-lineitems"
    ),
    path(
        "ags/lineitems/<str:deployment_id>/<int:lineitem_id>/scores/",
        api_views.ags_scores_view,
        name="lti-ags-scores",
    ),
    path("nrps/membership/<str:deployment_id>/", api_views.nrps_membership_view, name="lti-nrps"),
    # Admin (session-authenticated SPA)
    path("tools/", api_views.tools_collection_view, name="lti-tools"),
    path("tools/<int:tool_id>/", api_views.tool_detail_view, name="lti-tool-detail"),
    path("deployments/", api_views.deployments_list_view, name="lti-deployments"),
    path("deployments/create/", api_views.deployments_create_view, name="lti-deployments-create"),
]
