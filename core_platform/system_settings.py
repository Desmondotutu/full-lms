"""System Settings service (D3/D5 admin configuration).

Backs the admin System Settings page
(``frontend/src/pages/admin/SystemSettings.tsx`` via
``frontend/src/api/systemSettings.ts``) with the existing
:class:`~core_platform.models.AdminSetting` key/value store — the same
store the runtime consumers already read:

- ``workflow_engine.services._can_author_workflow``
  (``workflow_authoring_roles``)
- ``workflow_engine.models.WorkflowVersion.clean``
  (``workflow_custom_events_allowed``)
- ``operations.classroom_models.can_use_virtual_classroom``
  (``virtual_classroom_enabled``)
- ``connectors.etl.get_migration_mode`` (``migration_mode``)

Each setting is one ``AdminSetting`` row whose JSON ``value`` is
``{<value field>: ..., "description": str}`` — exactly the shape the
frontend renders and posts back. No second settings store is introduced;
``upload_quotas`` (see :mod:`core_platform.quotas`) already established
this pattern.

Reads never write: on a fresh database every setting falls back to
:data:`DEFAULT_SYSTEM_SETTINGS`, so the page loads before anything has
been saved (or seeded). Stored values are sanitised on read — a
hand-edited or legacy row degrades to the default for that field rather
than breaking the page, mirroring the clamping in
:func:`core_platform.quotas.get_quota_settings`.
"""
from __future__ import annotations

import copy

from django.db import transaction

from core_platform.rbac import ROLE_PERMISSIONS

#: D5 course-map "covered" rules (frontend select options A/B/C).
COURSE_MAP_COVERED_RULES = (
    "content_completed_and_graded_submitted",
    "content_viewed_only",
    "content_completed_and_graded_passed",
)

#: D1/D2 Blackboard migration modes (frontend select options).
MIGRATION_MODES = (
    "start_fresh",
    "import_historical",
)

#: D9 Blackboard parity feature toggles (frontend checkboxes).
BLACKBOARD_PARITY_FEATURES = (
    "grade_center_parity",
    "student_progress_tracking",
    "course_copy",
    "smart_notifications",
)

#: Legacy role strings found in stored settings, mapped to the real
#: assignable slug. ``qm`` was only ever a string in the workflow
#: authoring allowlist / seed command; the Quality Manager role slug is
#: ``quality_manager`` (see core_platform.rbac), which is also what the
#: frontend checkbox sends. Normalising on read/write means a row seeded
#: with ``qm`` displays — and, once saved, actually grants — correctly.
LEGACY_ROLE_ALIASES = {
    "qm": "quality_manager",
}

#: Roles an admin may put in ``workflow_authoring_roles``: any known
#: system role (the UI offers platform_admin / head_of_training /
#: quality_manager; the API accepts the wider known set so e.g.
#: institution_admin, which the workflow engine's built-in default
#: includes, is not silently un-settable). Unknown strings are rejected
#: so a typo cannot quietly lock everyone out of workflow authoring.
KNOWN_AUTHORING_ROLES = frozenset(ROLE_PERMISSIONS) | frozenset(
    LEGACY_ROLE_ALIASES
)

MAX_DESCRIPTION_LENGTH = 500

#: Effective settings when nothing is stored. The first three mirror the
#: ``set_default_admin_settings`` seed command; the rest mirror the
#: defaults the runtime consumers and the frontend fallbacks already use.
DEFAULT_SYSTEM_SETTINGS: dict[str, dict] = {
    "course_map_covered_rule": {
        "rule": "content_completed_and_graded_submitted",
        "description": "Option A: content completed + graded item submitted",
    },
    "workflow_authoring_roles": {
        "roles": ["platform_admin", "head_of_training", "quality_manager"],
        "description": (
            "Platform Admin, Head of Training, and Quality Manager "
            "may author workflow templates"
        ),
    },
    "workflow_custom_events_allowed": {
        "allowed": False,
        "description": "Custom templates may only reference existing KNOWN_EVENTS",
    },
    "virtual_classroom_enabled": {
        "enabled": False,
        "description": "Virtual classroom features are disabled",
    },
    "migration_mode": {
        "mode": "start_fresh",
        "description": "Start fresh; historical Blackboard data is not imported",
    },
    "blackboard_parity_features": {
        "features": [],
        "description": "No Blackboard parity features enabled",
    },
}

# key -> (value field name, validator kind, allowed values or None)
_SETTING_SPECS: dict[str, tuple[str, str, tuple[str, ...] | None]] = {
    "course_map_covered_rule": ("rule", "enum", COURSE_MAP_COVERED_RULES),
    "workflow_authoring_roles": ("roles", "roles", None),
    "workflow_custom_events_allowed": ("allowed", "bool", None),
    "virtual_classroom_enabled": ("enabled", "bool", None),
    "migration_mode": ("mode", "enum", MIGRATION_MODES),
    "blackboard_parity_features": (
        "features", "features", BLACKBOARD_PARITY_FEATURES,
    ),
}


def _normalise_roles(roles) -> list[str]:
    """Canonical role list: aliases resolved, unknowns dropped, de-duped."""
    normalised: list[str] = []
    for role in roles:
        if not isinstance(role, str):
            continue
        role = LEGACY_ROLE_ALIASES.get(role, role)
        if role in ROLE_PERMISSIONS and role not in normalised:
            normalised.append(role)
    return normalised


def _sanitise_value(key: str, value):
    """Return ``value`` if it is valid for ``key``, else the default.

    Used on read so a malformed stored row can never 500 the page or
    hand the frontend a shape it cannot render.
    """
    _field, kind, allowed = _SETTING_SPECS[key]
    default = DEFAULT_SYSTEM_SETTINGS[key][_field]
    if kind == "enum":
        return value if value in allowed else default
    if kind == "bool":
        return value if isinstance(value, bool) else default
    if kind == "roles":
        if not isinstance(value, list):
            return list(default)
        normalised = _normalise_roles(value)
        # An explicitly empty list is a real choice (nobody may author);
        # a non-empty list with no recognisable role is corruption and
        # falls back to the default rather than locking everyone out.
        return normalised if normalised or not value else list(default)
    if kind == "features":
        if not isinstance(value, list):
            return list(default)
        return [f for f in dict.fromkeys(value) if f in allowed]
    return default  # pragma: no cover - specs above are exhaustive


def get_system_settings() -> dict[str, dict]:
    """Effective system settings, defaults filling anything unset.

    Never writes and never raises on a missing table/row: a fresh
    deployment gets the documented defaults.
    """
    from core_platform.models import get_setting

    settings: dict[str, dict] = {}
    for key, default in DEFAULT_SYSTEM_SETTINGS.items():
        field = _SETTING_SPECS[key][0]
        try:
            stored = get_setting(key, None)
        except Exception:
            # Table not migrated yet (pre-deploy schema) — defaults,
            # same fallback as core_platform.quotas.get_quota_settings.
            stored = None
        if not isinstance(stored, dict):
            stored = {}
        description = stored.get("description")
        settings[key] = {
            field: _sanitise_value(key, stored.get(field)),
            "description": (
                description if isinstance(description, str)
                else default["description"]
            ),
        }
    return settings


def _validate_value(key: str, value) -> str | None:
    """Error message for an incoming value, or None when valid."""
    field, kind, allowed = _SETTING_SPECS[key]
    if kind == "enum":
        if value not in allowed:
            return f"'{field}' must be one of: {', '.join(allowed)}."
    elif kind == "bool":
        if not isinstance(value, bool):
            return f"'{field}' must be true or false."
    elif kind == "roles":
        if not isinstance(value, list) or not all(
            isinstance(role, str) for role in value
        ):
            return "'roles' must be a list of role names."
        unknown = [role for role in value if role not in KNOWN_AUTHORING_ROLES]
        if unknown:
            return f"Unknown role(s): {', '.join(unknown)}."
    elif kind == "features":
        if not isinstance(value, list) or not all(
            isinstance(feature, str) for feature in value
        ):
            return "'features' must be a list of feature names."
        unknown = [feature for feature in value if feature not in allowed]
        if unknown:
            return (
                f"Unknown feature(s): {', '.join(unknown)}. "
                f"Known features: {', '.join(allowed)}."
            )
    return None


def update_system_settings(settings, *, user=None) -> dict[str, dict]:
    """Validate and persist a (partial) settings update.

    ``settings`` maps setting keys to ``{<value field>, description}``
    objects; omitted keys and omitted sub-fields keep their current
    effective values. Validation is all-or-nothing: on any error a
    ``ValueError`` carrying a ``{key: message}`` dict is raised and
    nothing is written (the frontend displays
    ``errors.course_map_covered_rule`` verbatim, hence string messages).
    Returns the full effective settings after the update.
    """
    if not isinstance(settings, dict) or not settings:
        raise ValueError({
            "settings": "Provide at least one setting to update.",
        })

    current = get_system_settings()
    errors: dict[str, str] = {}
    merged: dict[str, dict] = {}

    for key, incoming in settings.items():
        if key not in _SETTING_SPECS:
            errors[key] = (
                "Unknown setting. Known settings: "
                + ", ".join(sorted(_SETTING_SPECS))
                + "."
            )
            continue
        field = _SETTING_SPECS[key][0]
        if not isinstance(incoming, dict):
            errors[key] = (
                f"Must be an object with '{field}' and 'description'."
            )
            continue
        unknown_fields = sorted(set(incoming) - {field, "description"})
        if unknown_fields:
            errors[key] = f"Unknown field(s): {', '.join(unknown_fields)}."
            continue
        if field in incoming:
            error = _validate_value(key, incoming[field])
            if error:
                errors[key] = error
                continue
        if "description" in incoming:
            description = incoming["description"]
            if not isinstance(description, str):
                errors[key] = "'description' must be a string."
                continue
            if len(description) > MAX_DESCRIPTION_LENGTH:
                errors[key] = (
                    f"'description' must be at most "
                    f"{MAX_DESCRIPTION_LENGTH} characters."
                )
                continue
        value = copy.deepcopy(current[key])
        if field in incoming:
            new_value = incoming[field]
            if key == "workflow_authoring_roles":
                new_value = _normalise_roles(new_value)
            elif key == "blackboard_parity_features":
                new_value = list(dict.fromkeys(new_value))
            value[field] = new_value
        if "description" in incoming:
            value["description"] = incoming["description"]
        merged[key] = value

    if errors:
        raise ValueError(errors)

    from core_platform.models import set_setting

    with transaction.atomic():
        for key, value in merged.items():
            set_setting(key, value, user=user)
    return get_system_settings()
