"""
Generic feature-flag engine (Unified Upgrade, Sprint 1 task 4).

Master plan global DoD: "New capability is behind a feature flag; flag
on/off verified." Every new capability the upgrade program ships is
dark-deployed behind a FeatureFlag row and evaluated through this engine —
never through ad-hoc settings checks.

Resolution semantics
--------------------
Given (key, user, tenant, institution):

1. No row at all  → disabled (dark by default; fail closed).
2. A global kill switch (scope=global, enabled=False) beats everything.
3. Otherwise the most specific *enabled* row wins:
   tenant (scope_id=tenant.pk) → institution (scope_id=institution.pk) → global.
   A specific disabled row masks a broader enabled row.
4. An enabled row then applies its restrictions:
   - ``roles``: empty list = all roles; otherwise user.role must be listed.
   - ``rollout_percentage``: deterministic per-user bucket (stable hashing),
     so a user is always in or out for a given key — no flip-flopping
     between requests.
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)


@dataclass
class FlagDecision:
    """Why a flag resolved the way it did — for logs, tests, and admin UIs."""

    enabled: bool
    key: str
    reason: str
    matched_scope: str | None = None  # 'global' | 'tenant' | 'institution' | None
    matched_id: int | None = None
    role_allowed: bool = True
    percentage_bucket: int | None = None


def _bucket_for(key: str, user_id: Any) -> int:
    """Deterministic 0-99 bucket for a user — stable across restarts."""
    digest = hashlib.sha256(f"{key}:{user_id}".encode()).hexdigest()
    return int(digest[:8], 16) % 100


@dataclass
class _Row:
    scope: str
    scope_id: int | None
    enabled: bool
    rollout_percentage: int
    roles: list


def _load_rows(key: str) -> list:
    """Fetch all flag rows for a key. Import inside the function so the
    engine is importable without Django app registry being ready (e.g. in
    pure unit tests that monkeypatch _load_rows)."""
    from .models import FeatureFlag

    return [
        _Row(row.scope, row.scope_id, row.enabled, row.rollout_percentage, list(row.roles or []))
        for row in FeatureFlag.objects.filter(key=key)
    ]


def flag_decision(
    key: str,
    *,
    user: Any = None,
    tenant: Any = None,
    institution_id: Any = None,
) -> FlagDecision:
    """Resolve a capability flag and explain why."""
    try:
        rows = _load_rows(key)
    except Exception as exc:  # DB unavailable → fail closed, loudly logged
        logger.error("FeatureFlag lookup failed for %s: %s", key, exc)
        return FlagDecision(False, key, "lookup_failed")

    if not rows:
        return FlagDecision(False, key, "no_flag_row")

    user_role = getattr(user, "role", "") if user is not None else ""
    user_id = getattr(user, "id", None)

    # 2) Global kill switch
    for row in rows:
        if row.scope == "global" and not row.enabled:
            return FlagDecision(False, key, "global_kill_switch", "global")

    # 3) Most specific EXISTING row decides, enabled or not
    #    (tenant > institution > global). A specific disabled row masks a
    #    broader enabled row; a missing specific row falls through.
    candidates = []
    if tenant is None:
        tenant_pk = None
    elif isinstance(tenant, int):
        tenant_pk = tenant
    else:
        tenant_pk = getattr(tenant, "pk", None)
    if tenant_pk is not None:
        candidates.append(("tenant", tenant_pk))
    if institution_id is not None:
        candidates.append(("institution", institution_id))
    candidates.append(("global", None))

    chosen = None
    matched = None
    for scope, scope_id in candidates:
        row = next(
            (
                r
                for r in rows
                if r.scope == scope and (scope_id == r.scope_id if scope != "global" else True)
            ),
            None,
        )
        if row is not None:
            chosen = row
            matched = (scope, scope_id)
            break  # the most specific existing row decides, enabled or not

    if chosen is None or not chosen.enabled:
        return FlagDecision(
            False,
            key,
            "scope_disabled",
            matched[0] if matched else None,
            matched[1] if matched else None,
        )

    # 4a) Role restriction
    if chosen.roles and user_role not in chosen.roles:
        return FlagDecision(
            False,
            key,
            "role_not_allowed",
            matched[0],
            matched[1],
            role_allowed=False,
        )

    # 4b) Percentage rollout (users only; anonymous → only 100%)
    if user_id is None:
        bucket = None
        if chosen.rollout_percentage < 100:
            return FlagDecision(
                False,
                key,
                "anonymous_user",
                matched[0],
                matched[1],
                percentage_bucket=None,
            )
    else:
        bucket = _bucket_for(key, user_id)
        if bucket >= chosen.rollout_percentage:
            return FlagDecision(
                False,
                key,
                "outside_rollout_percentage",
                matched[0],
                matched[1],
                percentage_bucket=bucket,
            )

    return FlagDecision(True, key, "enabled", matched[0], matched[1], True, bucket)


def is_enabled(
    key: str,
    *,
    user: Any = None,
    tenant: Any = None,
    institution_id: Any = None,
) -> bool:
    """Boolean convenience wrapper around flag_decision()."""
    return flag_decision(key, user=user, tenant=tenant, institution_id=institution_id).enabled
