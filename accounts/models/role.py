"""
Built-in system roles (the institution-wide category).

docs/role_extract_for_reference.txt Part I §1.1 defines the Union Rule:
"When a user is assigned multiple roles, they receive the union of all
privileges across all roles." That needs a user to *hold* more than one
role, which a single ``CustomUser.role`` char field cannot express.

This model is the catalogue of code-defined system roles. ``slug`` is the
key into ``core_platform.rbac.ROLE_PERMISSIONS`` — the permissions
themselves stay in code, so the matrix remains reviewable in one place and
a tenant cannot widen a built-in role by editing the database row. That is
what keeps the master plan's "freeze the roles, new permissions are
additive only" rule enforceable.

Deliberately distinct from ``accounts.models.custom_role.CustomRole``:

  * ``Role``          — built-in, global, permissions from code.
  * ``CustomRole``    — tenant-defined, permissions stored in the DB.

``CustomUser.role`` is kept as the *primary* role. It is what the UI
labels, what Login As reports, and what every pre-existing reader of the
field expects; ``CustomUser.roles`` carries the additional ones. A user
with no ``roles`` rows behaves exactly as before, so this is additive.
"""

from django.db import models


class Role(models.Model):
    """A built-in system role, mirroring a key of ROLE_PERMISSIONS."""

    slug = models.SlugField(
        max_length=64,
        unique=True,
        help_text="Must match a key in core_platform.rbac.ROLE_PERMISSIONS.",
    )
    name = models.CharField(max_length=100)
    description = models.TextField(blank=True)
    # Part I §1.2: System roles are institution-wide; course & organization
    # roles are per-course and live on academic.TeachingAssignment instead.
    # Recorded here so the admin UI can group the catalogue correctly
    # without a second lookup.
    SCOPE_SYSTEM = "system"
    SCOPE_COURSE = "course"
    scope = models.CharField(
        max_length=16,
        choices=[(SCOPE_SYSTEM, "System (institution-wide)"),
                 (SCOPE_COURSE, "Course (per-offering)")],
        default=SCOPE_SYSTEM,
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "roles"
        ordering = ["scope", "name"]

    def __str__(self):
        return self.name

    @property
    def permission_values(self) -> list[str]:
        """This role's permissions, resolved from code — never the DB."""
        from core_platform.rbac import ROLE_PERMISSIONS

        return sorted(
            p.value for p in ROLE_PERMISSIONS.get(self.slug, set())
        )
