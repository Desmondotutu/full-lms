"""
Tenant-defined custom roles (TG-6.4).

The system keeps a code-defined set of built-in roles (see
``core_platform.rbac.ROLE_PERMISSIONS`` — platform_admin, tenant_admin,
instructor, student, guest, and the rest of the Part VII hierarchy).
CustomRole lets
each tenant define additional roles backed by the RBAC permission catalogue
in core_platform.rbac. The default permission engine is extended in
core_platform.rbac to consult custom roles at check time.

Roles are tenant-scoped (live in each tenant schema); permission strings are
validated against the canonical Permission enum so typos can't silently grant
nothing (or worse, escalate).
"""

from django.db import models
from django.core.exceptions import ValidationError


def validate_permission_string(value: str) -> None:
    """Permission strings must exist in the canonical Permission catalogue."""
    from core_platform.rbac import Permission

    valid = {p.value for p in Permission}
    if value not in valid:
        raise ValidationError(f"Unknown permission: '{value}'.")


class CustomRole(models.Model):
    """A tenant-defined role with an explicit permission set."""

    name = models.CharField(max_length=100, unique=True)
    # Tenant scoping: accounts is a shared app, so roles live in the public
    # schema. A NULL tenant means the role is platform-wide; otherwise it is
    # only visible/assignable within that tenant.
    tenant = models.ForeignKey(
        "tenants.Tenant",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="custom_roles",
    )
    description = models.TextField(blank=True)
    permissions = models.ManyToManyField(
        "CustomRolePermission",
        blank=True,
        related_name="roles",
    )
    # Which built-in role this role is based on (e.g. derived defaults).
    # max_length 64 matches Role.slug; the realignment added roles longer
    # than the old 20 (`chief_flight_instructor` is 23).
    base_role = models.CharField(max_length=64, blank=True)
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.SET_NULL,
        null=True,
        related_name="custom_roles_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "custom_roles"
        ordering = ["name"]

    def __str__(self):
        return self.name

    def clean(self):
        from core_platform.rbac import ROLE_PERMISSIONS, resolve_role_slug

        # Retired slugs (`registrar`, `observer`, ...) resolve through
        # RETIRED_ROLE_MAP so a pre-existing row keeps validating.
        if self.base_role and resolve_role_slug(self.base_role) not in ROLE_PERMISSIONS:
            raise ValidationError(f"Unknown base role: '{self.base_role}'.")


class CustomRolePermission(models.Model):
    """A single permission grant attached to one or more CustomRoles."""

    permission = models.CharField(
        max_length=64,
        unique=True,
        validators=[validate_permission_string],
        help_text="Canonical permission string from core_platform.rbac.",
    )

    class Meta:
        db_table = "custom_role_permissions"

    def __str__(self):
        return self.permission


class CustomUserRoleAssignment(models.Model):
    """Assigns a custom role to a user within the current tenant schema."""

    user = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.CASCADE,
        related_name="custom_role_assignments",
    )
    role = models.ForeignKey(
        CustomRole,
        on_delete=models.CASCADE,
        related_name="user_assignments",
    )
    assigned_by = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.SET_NULL,
        null=True,
        related_name="custom_role_assignments_granted",
    )
    assigned_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "custom_role_assignments"
        unique_together = [("user", "role")]

    def __str__(self):
        return f"{self.user} → {self.role}"
