"""
Workflow engine service layer (T-WF-01/02).

Business rules:
* Creating a new version of a template flips the previous current version to
  ``is_current=False`` — live rules keep pointing at their (old) version and
  are therefore never silently changed.
* Creating a new version validates that the definition references only
  existing events (D3 ruling).
"""
from __future__ import annotations

from django.core.exceptions import ValidationError
from django.db import transaction

from .models import WorkflowVersion

# Whoever runs the institution's automations. ``institution_admin`` is included
# because workflows are institution-wide and the administrator console that
# hosts the authoring screen is theirs; the D3 setting
# ``workflow_authoring_roles`` overrides this list wholesale.
#
# That override is how institution_admin got locked out in practice: the
# seeded setting (set_default_admin_settings) lists only platform_admin /
# head_of_training / qm, so the code default above never applied. The RBAC
# grant (Permission.WORKFLOW_MANAGE, held by institution_admin and — as
# the super role — platform_admin) is therefore checked first and cannot
# be configured away by that setting; the allowlist below remains the way
# head_of_training / quality_manager are admitted.
DEFAULT_AUTHORING_ROLES = [
    "platform_admin",
    "institution_admin",
    "head_of_training",
    "quality_manager",
    # Legacy slug for quality_manager, still present in seeded settings.
    "qm",
]

# The TOE seed renamed the workflow allowlist's legacy ``qm`` string to
# the real ``quality_manager`` role; treat the two as one on both sides
# of the comparison so a seeded list and a current user still meet.
_ROLE_ALIASES = {"qm": "quality_manager"}


def _can_author_workflow(user) -> bool:
    """Check if user can author workflow templates (from D3 settings).

    If no user provided (system-level operations like seed commands), allow.
    """
    if not user or not user.is_authenticated:
        # Allow system-level operations (e.g., seed commands)
        return True

    # RBAC grant first: institution_admin (and platform_admin, which
    # holds every permission) manage workflows per TOE, whatever the
    # configurable allowlist below currently says. Custom roles carrying
    # workflow.manage are honoured through has_permission too.
    from core_platform.rbac import (
        Permission,
        effective_system_roles,
        has_permission,
    )

    if has_permission(user, Permission.WORKFLOW_MANAGE):
        return True

    try:
        from core_platform.models import get_setting
        setting = get_setting("workflow_authoring_roles", {}) or {}
        allowed_roles = setting.get(
            "roles", DEFAULT_AUTHORING_ROLES,
        )
    except Exception:
        # Default to common admin roles if settings unreadable
        allowed_roles = DEFAULT_AUTHORING_ROLES

    allowed = {_ROLE_ALIASES.get(role, role) for role in allowed_roles}
    # Union Rule: any of the user's system roles may admit them, not
    # only the primary one.
    return any(
        _ROLE_ALIASES.get(role, role) in allowed
        for role in effective_system_roles(user)
    )


def create_new_version(template, *, definition: dict, created_by=None):
    """Create a new immutable version of a template.

    The previous current version is demoted; the new version becomes current.
    Live rules instantiated from older versions are not affected.
    """
    if not template.pk:
        raise ValidationError("Template must be saved before versioning.")

    # Check authoring permission (D3 ruling)
    if not _can_author_workflow(created_by):
        raise ValidationError(
            "You do not have permission to author workflow templates. "
            "Only platform_admin, institution_admin, head_of_training, and "
            "quality_manager roles may create templates."
        )

    next_number = (template.versions.order_by("-version_number")
                   .values_list("version_number", flat=True).first() or 0) + 1

    version = WorkflowVersion(
        template=template,
        version_number=next_number,
        definition=definition,
        is_current=True,
        created_by=created_by,
    )
    # Demote the prior current version *before* validating/saving the new one:
    # the partial unique constraint (one current per template) would otherwise
    # be flagged by full_clean while the old current still exists.
    with transaction.atomic():
        WorkflowVersion.objects.filter(
            template=template, is_current=True,
        ).update(is_current=False)
        # Validate the definition (event vocabulary) before persisting.
        version.full_clean()
        version.save()
    return version

