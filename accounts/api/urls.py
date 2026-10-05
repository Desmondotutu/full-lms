"""Auth API URL routing."""
from django.urls import path, include
from rest_framework.routers import DefaultRouter

from . import views
from . import password_reset_views
from . import mfa_views
from . import sso_views
from . import privacy_views
from . import policy_views
from .admin_views import AdminUserViewSet, AdminGroupViewSet, AdminPermissionViewSet
from .tenant_admin_views import AdminTenantViewSet, EnrollmentAuditViewSet
from .custom_role_views import CustomRoleViewSet

router = DefaultRouter()
router.register(r"admin/users", AdminUserViewSet, basename="admin-user")
router.register(r"admin/groups", AdminGroupViewSet, basename="admin-group")
router.register(r"admin/permissions", AdminPermissionViewSet, basename="admin-permission")
router.register(r"admin/tenants", AdminTenantViewSet, basename="admin-tenant")
router.register(r"admin/enrollment-audits", EnrollmentAuditViewSet, basename="admin-enrollment-audit")
router.register(r"admin/roles", CustomRoleViewSet, basename="admin-custom-role")

urlpatterns = [
    path("", include(router.urls)),
    path("auth/csrf/", views.csrf_view, name="api-csrf"),
    path("i18n/", views.i18n_view, name="api-i18n"),
    path("auth/language/", views.language_update_view, name="api-language-update"),
    path("auth/login/", views.login_view, name="api-login"),
    path("auth/logout/", views.logout_view, name="api-logout"),
    path("auth/me/", views.me_view, name="api-me"),
    path("auth/me/update/", views.me_update_view, name="api-me-update"),
    path("auth/change-password/", views.change_password_view, name="api-change-password"),
    path("auth/forgot-password/", password_reset_views.forgot_password_view, name="api-forgot-password"),
    path("auth/reset-password/", password_reset_views.reset_password_view, name="api-reset-password"),
    path("auth/accept-invitation/", password_reset_views.accept_invitation_view, name="api-accept-invitation"),
    path("auth/invite-user/", password_reset_views.invite_user_view, name="api-invite-user"),
    path("auth/mfa/setup/", mfa_views.mfa_setup_view, name="api-mfa-setup"),
    path("auth/mfa/activate/", mfa_views.mfa_activate_view, name="api-mfa-activate"),
    path("auth/mfa/verify/", mfa_views.mfa_verify_view, name="api-mfa-verify"),
    path("auth/mfa/disable/", mfa_views.mfa_disable_view, name="api-mfa-disable"),
    path("auth/mfa/recovery/regenerate/", mfa_views.mfa_recovery_regenerate_view, name="api-mfa-recovery-regen"),
    path("auth/mfa/status/", mfa_views.mfa_status_view, name="api-mfa-status"),
    path("auth/sso/begin/", sso_views.sso_begin_view, name="api-sso-begin"),
    path("auth/sso/callback/", sso_views.sso_callback_view, name="api-sso-callback"),
    path("auth/sso/config/", sso_views.sso_config_view, name="api-sso-config"),
    path("auth/sso/discover/", sso_views.sso_discover_view, name="api-sso-discover"),
    path("privacy/overview/", privacy_views.privacy_overview_view, name="api-privacy-overview"),
    path("privacy/consents/", privacy_views.consent_update_view, name="api-privacy-consents"),
    path("privacy/requests/", privacy_views.privacy_requests_view, name="api-privacy-requests"),
    path("privacy/requests/<int:request_id>/cancel/", privacy_views.privacy_request_cancel_view, name="api-privacy-request-cancel"),
    path("privacy/requests/<int:request_id>/review/", privacy_views.privacy_request_review_view, name="api-privacy-request-review"),
    path("users/search/", views.user_search_view, name="api-user-search"),
    path("auth/login-as/exit/", views.login_as_exit_view, name="api-login-as-exit"),
    path("mcp/users/", views.mcp_user_discovery_view, name="api-mcp-user-discovery"),
    path("students/<int:student_id>/consent/", privacy_views.student_consent_view, name="api-student-consent"),
    path("tenant-info/", views.tenant_info_view, name="api-tenant-info"),
    # Admin policy surfaces (ADMIN-TAB-UI-SPEC §3) — real enforced policy,
    # read-only until a settings store exists; brand patch is contrast-gated.
    path("admin/password-policy/", policy_views.password_policy_view, name="api-admin-password-policy"),
    path("admin/session-policy/", policy_views.session_policy_view, name="api-admin-session-policy"),
    path("admin/notification-defaults/", policy_views.notification_defaults_view, name="api-admin-notification-defaults"),
    path("admin/tenants/self/", policy_views.tenant_self_patch_view, name="api-admin-tenant-self"),
]
