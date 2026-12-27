"""System Settings API (D3/D5 admin configuration).

- GET  /api/v1/system-settings/        — effective settings (defaults
  when nothing is stored; never 404s on a fresh database).
- POST /api/v1/system-settings/update/ — partial update, body
  ``{"settings": {<key>: {<value field>, "description"}, ...}}``;
  returns the full effective settings. Validation failures are
  ``400 {"errors": {<key>: "<message>"}}`` — the shape
  ``SystemSettings.tsx`` reads (``errors.course_map_covered_rule``).

These are the routes ``frontend/src/api/systemSettings.ts`` calls; the
backend half was missing, so the admin page 404'd. Settings persist in
``AdminSetting`` via :mod:`core_platform.system_settings`.

Access matches the frontend router guard (``platform_admin`` /
``head_of_training``). ``SYSTEM_SETTINGS_MANAGE`` alone would lock the
Head of Training out — that permission is granted only to
``platform_admin`` in ``core_platform.rbac.ROLE_PERMISSIONS`` — so the
check is: either router role (primary or additional, per the Union
Rule), or holding ``SYSTEM_SETTINGS_MANAGE`` (e.g. via a custom role).
Every mutation is audit-logged, like branding/quotas.
"""
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response

from core_platform.audit import AuditEventAction, AuditLogger
from core_platform.rbac import Permission, effective_system_roles, has_permission
from core_platform.system_settings import (
    get_system_settings,
    update_system_settings,
)

#: Roles the frontend router admits to the System Settings page.
SYSTEM_SETTINGS_ROLES = frozenset({"platform_admin", "head_of_training"})


class CanManageSystemSettings(BasePermission):
    """Platform Admin / Head of Training, or SYSTEM_SETTINGS_MANAGE."""

    message = (
        "System settings are restricted to Platform Admins and the "
        "Head of Training."
    )

    def has_permission(self, request, view):
        user = request.user
        if not user or not user.is_authenticated or not user.is_active:
            return False
        if SYSTEM_SETTINGS_ROLES.intersection(effective_system_roles(user)):
            return True
        return has_permission(user, Permission.SYSTEM_SETTINGS_MANAGE)


@api_view(["GET"])
@permission_classes([IsAuthenticated, CanManageSystemSettings])
def system_settings_view(request):
    """GET /api/v1/system-settings/ — current effective settings."""
    return Response(get_system_settings())


@api_view(["POST"])
@permission_classes([IsAuthenticated, CanManageSystemSettings])
def system_settings_update_view(request):
    """POST /api/v1/system-settings/update/ — apply a partial update."""
    data = request.data
    if not isinstance(data, dict):
        return Response(
            {"errors": {"settings": "Request body must be a JSON object."}},
            status=status.HTTP_400_BAD_REQUEST,
        )
    unknown = sorted(set(data) - {"settings"})
    if unknown:
        return Response(
            {"errors": {
                "settings": f"Unknown field(s): {', '.join(unknown)}.",
            }},
            status=status.HTTP_400_BAD_REQUEST,
        )
    try:
        updated = update_system_settings(
            data.get("settings"), user=request.user,
        )
    except ValueError as exc:
        errors = exc.args[0] if exc.args and isinstance(exc.args[0], dict) else {
            "settings": str(exc),
        }
        return Response(
            {"errors": errors}, status=status.HTTP_400_BAD_REQUEST,
        )
    AuditLogger().log(
        actor=request.user,
        action=AuditEventAction.SETTINGS_SYSTEM_UPDATED,
        target_type="admin_setting",
        target_id="system_settings",
        request=request,
        metadata={
            "updated_keys": sorted(data["settings"]),
            "settings": {
                key: updated[key] for key in sorted(data["settings"])
            },
        },
    )
    return Response(updated)
