"""
Feature-flag gating for the collaboration surface (Phase 4 Sprint 19).

The master plan's Definition of Done requires every new capability to ship
behind a flag with the on/off path verified. Before Sprint 19 the flag engine
existed (``ai.flags``) and was readable over the API, but no view consulted
it — so the gate below is the pattern the rest of Phase 4 should follow.

Fail-closed by construction: a flag with no row is disabled, so forgetting to
seed the flag means the capability is dark, not open.
"""

from __future__ import annotations

from rest_framework import status
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import BasePermission


class FlagDisabled(PermissionDenied):
    """
    403 carrying the flag key.

    Raised rather than returned, because DRF renders an exception's ``detail``
    through its own handler — overriding ``permission_denied`` returns a
    Response from the wrong place and, on the flag-off path, leaves the client
    with an empty body it cannot act on.
    """

    status_code = status.HTTP_403_FORBIDDEN

    def __init__(self, key: str):
        self.detail = {
            "detail": "Feature is not enabled.",
            "code": "feature_disabled",
            "feature": key,
        }
        super().__init__(self.detail)


class FlagEnabled(BasePermission):
    """Deny unless the view's ``required_flag`` is on for this request's user."""

    message = "Feature is not enabled."

    def has_permission(self, request, view) -> bool:
        key = getattr(view, "required_flag", None)
        if not key:
            # A view with no declared flag is a programming error, not an
            # open door: fail the request rather than the deployment.
            raise FlagDisabled("undeclared")

        from ai.flags import is_enabled

        tenant = getattr(request, "tenant", None)
        enabled = is_enabled(key, user=request.user, tenant=tenant)
        view.flag_decision_enabled = enabled
        view.flag_key = key
        if not enabled:
            raise FlagDisabled(key)
        return True


def flag_enabled(key: str) -> bool:
    """Boolean check for a raw (non-DRF) view — the ICS feed and CalDAV."""
    from ai.flags import is_enabled

    return is_enabled(key)


#: Flag keys owned by Sprint 19.
FLAG_CALENDAR = "calendar.unified"
FLAG_CONVERSATIONS = "communications.suite"
FLAG_PUSH = "notifications.push"
FLAG_AGENT_TOOLS = "agent.conversational_tools"
