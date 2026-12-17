"""
Feature-flag gating for the standards app (Phase 4 Sprint 20).

Sprint 19 established the pattern this follows: a flag with no row is
**disabled**, so forgetting to seed it leaves the capability dark rather than
open, and a view that declares no flag is a programming error that fails the
request rather than an open door.

Four flags, one per standard, because they have genuinely different risk
profiles: a broken xAPI LRS is a noisy integration failure, while broken SCORM
runtime silently corrupts every learner's e-learning progress and is invisible
until someone reads a gradebook.

A fifth gates the vendor connectors, which are not a standard at all and are
therefore *not* filed under any of the four — they need their own switch because
they are the only surface here that hands a learner's work to a third party.
"""

from __future__ import annotations

from rest_framework.permissions import BasePermission

from collaboration.permissions import FlagDisabled  # noqa: F401  (shared contract)

FLAG_SCORM = "standards.scorm"
FLAG_CMI5 = "standards.cmi5"
FLAG_AICC = "standards.aicc"
FLAG_XAPI = "standards.xapi"
FLAG_TOOLS = "standards.tools"

ALL_FLAGS = (FLAG_SCORM, FLAG_CMI5, FLAG_AICC, FLAG_XAPI, FLAG_TOOLS)


def flag_enabled(key: str, *, user=None, tenant=None) -> bool:
    from ai.flags import is_enabled

    return is_enabled(key, user=user, tenant=tenant)


class FlagEnabled(BasePermission):
    """Deny unless the view's ``required_flag`` is on for this request's user."""

    message = "Feature is not enabled."

    def has_permission(self, request, view) -> bool:
        key = getattr(view, "required_flag", None)
        if not key:
            raise FlagDisabled("undeclared")
        enabled = flag_enabled(
            key,
            user=request.user,
            tenant=getattr(request, "tenant", None),
        )
        view.flag_decision_enabled = enabled
        view.flag_key = key
        if not enabled:
            raise FlagDisabled(key)
        return True
