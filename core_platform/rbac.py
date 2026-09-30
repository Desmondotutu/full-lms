"""
RBAC Policy Framework for AviatoLMS.

Deny-by-default enforcement with role-based, scope-based, and object-level
authorization. All API endpoints and service calls must pass through the policy
engine before granting access.

Design principles:
1. DENY by default — no permission unless explicitly granted
2. Roles are assigned at tenant or organization scope
3. Permissions can be checked at tenant, organization, or object level
4. The policy engine is testable in isolation
"""
from __future__ import annotations

import functools
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Optional


# ---------------------------------------------------------------------------
# Permission definitions — extend as new modules come online
# ---------------------------------------------------------------------------

class Permission(Enum):
    """Canonical permission set for AviatoLMS."""

    # Platform-level
    PLATFORM_MANAGE = "platform.manage"                # Manage platform settings
    PLATFORM_VIEW_TENANTS = "platform.view_tenants"     # List/view all tenants
    PLATFORM_MANAGE_TENANTS = "platform.manage_tenants" # Create/suspend tenants

    # Tenant admin
    TENANT_MANAGE = "tenant.manage"                     # Manage tenant settings
    TENANT_VIEW_USERS = "tenant.view_users"             # List users in tenant
    TENANT_MANAGE_USERS = "tenant.manage_users"         # Invite/deactivate users
    TENANT_VIEW_ANALYTICS = "tenant.view_analytics"

    # Courses & Content
    COURSE_CREATE = "course.create"
    COURSE_EDIT = "course.edit"
    COURSE_DELETE = "course.delete"
    COURSE_VIEW = "course.view"
    COURSE_PUBLISH = "course.publish"

    # Enrollment
    ENROLLMENT_MANAGE = "enrollment.manage"
    ENROLLMENT_VIEW = "enrollment.view"

    # Assessment
    ASSESSMENT_CREATE = "assessment.create"
    ASSESSMENT_GRADE = "assessment.grade"
    ASSESSMENT_VIEW = "assessment.view"

    # Gradebook
    GRADEBOOK_VIEW = "gradebook.view"
    GRADEBOOK_EDIT = "gradebook.edit"

    # Files
    FILE_UPLOAD = "file.upload"
    FILE_DOWNLOAD = "file.download"
    FILE_DELETE = "file.delete"

    # Audit
    AUDIT_VIEW = "audit.view"
    AUDIT_EXPORT = "audit.export"


# ---------------------------------------------------------------------------
# Role → Permission mapping (defaults — per-tenant overrides possible later)
# ---------------------------------------------------------------------------

ROLE_PERMISSIONS: dict[str, set[Permission]] = {
    "platform_admin": {
        Permission.PLATFORM_MANAGE,
        Permission.PLATFORM_VIEW_TENANTS,
        Permission.PLATFORM_MANAGE_TENANTS,
        Permission.AUDIT_VIEW,
        Permission.AUDIT_EXPORT,
    },
    "tenant_admin": {
        Permission.TENANT_MANAGE,
        Permission.TENANT_VIEW_USERS,
        Permission.TENANT_MANAGE_USERS,
        Permission.TENANT_VIEW_ANALYTICS,
        Permission.COURSE_CREATE,
        Permission.COURSE_EDIT,
        Permission.COURSE_DELETE,
        Permission.COURSE_VIEW,
        Permission.COURSE_PUBLISH,
        Permission.ENROLLMENT_MANAGE,
        Permission.ENROLLMENT_VIEW,
        Permission.ASSESSMENT_CREATE,
        Permission.ASSESSMENT_GRADE,
        Permission.ASSESSMENT_VIEW,
        Permission.GRADEBOOK_VIEW,
        Permission.GRADEBOOK_EDIT,
        Permission.FILE_UPLOAD,
        Permission.FILE_DOWNLOAD,
        Permission.FILE_DELETE,
        Permission.AUDIT_VIEW,
    },
    "instructor": {
        Permission.COURSE_CREATE,
        Permission.COURSE_EDIT,
        Permission.COURSE_VIEW,
        Permission.ENROLLMENT_VIEW,
        Permission.ASSESSMENT_CREATE,
        Permission.ASSESSMENT_GRADE,
        Permission.ASSESSMENT_VIEW,
        Permission.GRADEBOOK_VIEW,
        Permission.GRADEBOOK_EDIT,
        Permission.FILE_UPLOAD,
        Permission.FILE_DOWNLOAD,
    },
    "student": {
        Permission.COURSE_VIEW,
        Permission.ENROLLMENT_VIEW,
        Permission.ASSESSMENT_VIEW,
        Permission.GRADEBOOK_VIEW,
        Permission.FILE_DOWNLOAD,
    },
    "registrar": {
        Permission.TENANT_VIEW_USERS,
        Permission.ENROLLMENT_MANAGE,
        Permission.ENROLLMENT_VIEW,
        Permission.COURSE_VIEW,
        Permission.GRADEBOOK_VIEW,
    },
    "observer": {
        Permission.COURSE_VIEW,
        Permission.ASSESSMENT_VIEW,
        Permission.GRADEBOOK_VIEW,
    },
}


# ---------------------------------------------------------------------------
# Policy engine
# ---------------------------------------------------------------------------

@dataclass
class AuthContext:
    """The full context against which an authorization decision is made."""

    user: Any                        # CustomUser instance
    tenant_schema: str               # Current schema name ('public' = platform)
    organization_id: Optional[int] = None   # Optional org-scoped check
    object_owner_id: Optional[int] = None   # Optional object-level check
    tenant: Any = None               # Optional Tenant object for feature-flag checks


class PolicyViolation(Exception):
    """Raised when access is denied."""

    def __init__(self, permission: Permission, context: AuthContext, reason: str = ""):
        self.permission = permission
        self.context = context
        self.reason = reason
        super().__init__(
            f"Access denied: {permission.value} for "
            f"{context.user.email} in {context.tenant_schema}. {reason}"
        )


def has_permission(user: Any, permission: Permission) -> bool:
    """
    Check whether a user has a specific permission based on their role.

    This is the core permission check. It looks up the user's role in
    ROLE_PERMISSIONS and returns True only if the permission is explicitly
    granted. Platform admins get all permissions when in the public schema.

    Custom roles (tenant-defined, accounts.models.CustomRole) are consulted
    last so tenants can grant extra permissions to users via custom roles.
    """
    if not user or not user.is_active:
        return False

    role_perms = ROLE_PERMISSIONS.get(user.role, set())
    if permission in role_perms:
        return True

    # Tenant-defined custom roles (TG-6.4). A user holds a custom role via
    # CustomUserRoleAssignment; the role's permission set is stored in DB.
    try:
        from accounts.models.custom_role import (
            CustomRolePermission,
            CustomUserRoleAssignment,
        )

        assignment_qs = CustomUserRoleAssignment.objects.filter(
            user_id=getattr(user, "id", None), role__is_active=True
        )
        if not assignment_qs.exists():
            return False
        return CustomRolePermission.objects.filter(
            roles__in=[a.role_id for a in assignment_qs],
            permission=permission.value,
        ).exists()
    except Exception:
        # Table missing (pre-migration) or schema error → default deny.
        return False


def authorize(
    permission: Permission,
    context: AuthContext,
    *,
    allow_same_user: bool = False,
    target_user_id: Optional[int] = None,
) -> bool:
    """
    Full authorization check: role permission + scope + optional object-level.

    Raises PolicyViolation if access is denied.
    Returns True if access is granted.

    Args:
        permission: The permission being checked.
        context: Full AuthContext (user, tenant, org, object owner).
        allow_same_user: If True and target_user_id matches context.user.id, allow.
        target_user_id: Optional target user ID for self-access checks.
    """
    # 1. Same-user bypass (for profile edits, password changes, etc.)
    if allow_same_user and target_user_id and target_user_id == context.user.id:
        return True

    # 2. Platform admin blanket access (platform-scoped permissions only in public)
    if context.user.role == "platform_admin" and context.user.is_global_user:
        if context.tenant_schema == "public":
            return True
        # Platform admin in a tenant schema: still check granular permissions

    # 3. Check role-based permission
    if not has_permission(context.user, permission):
        # Instructor override: if tenant admin has enabled course creation for
        # instructors, allow COURSE_CREATE and COURSE_EDIT even though they are
        # not in the default instructor permission set.
        if (
            context.tenant is not None
            and context.user.role == "instructor"
            and permission
            == Permission.COURSE_CREATE
            and context.tenant.allow_instructor_course_creation
        ):
            pass  # permitted via tenant feature flag
        else:
            raise PolicyViolation(
                permission, context,
                reason=f"Role '{context.user.role}' does not grant '{permission.value}'.",
            )

    # 4. Object-level ownership check (optional)
    if context.object_owner_id is not None:
        if context.object_owner_id != context.user.id:
            raise PolicyViolation(
                permission, context,
                reason="User is not the owner of this resource.",
            )

    return True


def require_perm(permission: Permission):
    """
    Decorator for view functions / DRF actions that enforces a permission.

    Usage:
        @require_perm(Permission.COURSE_EDIT)
        def edit_course(request, course_id):
            ...

    The decorator reads the authenticated user from request.user and the
    tenant from request.tenant. Returns a 403 JSON response on denial
    rather than raising an unhandled exception.
    """
    def decorator(func: Callable) -> Callable:
        @functools.wraps(func)
        def wrapper(view, request, *args, **kwargs):
            from django.http import JsonResponse
            from .tenant_context import get_current_tenant_schema

            ctx = AuthContext(
                user=request.user,
                tenant_schema=get_current_tenant_schema(),
                tenant=getattr(request, "tenant", None),
            )
            try:
                authorize(permission, ctx)
            except PolicyViolation as e:
                return JsonResponse(
                    {"error": "forbidden", "detail": str(e)},
                    status=403,
                )
            return func(view, request, *args, **kwargs)

        return wrapper
    return decorator


# ---------------------------------------------------------------------------
# Authorization test harness helpers
# ---------------------------------------------------------------------------

def permission_matrix() -> dict[str, set[str]]:
    """
    Return the full role × permission matrix for test verification.

    Returns:
        {role_name: {"course.create", "course.edit", ...}}
    """
    return {
        role: {p.value for p in perms}
        for role, perms in ROLE_PERMISSIONS.items()
    }


def assert_deny_by_default(user: Any, permission: Permission) -> None:
    """
    Test helper: assert that a user without explicit permission is DENIED.

    Usage:
        def test_student_cannot_create_courses(student_user):
            assert_deny_by_default(student_user, Permission.COURSE_CREATE)
    """
    assert not has_permission(user, permission), (
        f"DENY-BY-DEFAULT VIOLATION: {user.role} has '{permission.value}' "
        f"but should NOT. Add it to ROLE_PERMISSIONS['{user.role}'] only if intended."
    )


def assert_has_permission(user: Any, permission: Permission) -> None:
    """
    Test helper: assert that a user has the expected permission.

    Usage:
        def test_instructor_can_create_assessment(instructor_user):
            assert_has_permission(instructor_user, Permission.ASSESSMENT_CREATE)
    """
    assert has_permission(user, permission), (
        f"MISSING PERMISSION: {user.role} should have '{permission.value}' "
        f"but it's not in ROLE_PERMISSIONS['{user.role}']."
    )
