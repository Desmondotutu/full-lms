"""
Activity-tracking middleware (P2 item 9).

Sits after ``AuthenticationMiddleware`` (session auth populates
``request.user`` there; the frontend is session-cookie based). Token-
authenticated API clients bypass it — their last access simply is not
recorded, which the activity table shows as "never" rather than a
fabricated time.

Tracking runs *after* the response is produced and never raises, so a
tracking failure cannot fail the request it rode on.
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


class ActivityTrackingMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        try:
            user = getattr(request, "user", None)
            if user is not None and getattr(user, "is_authenticated", False):
                from academic.services.activity_tracking_service import record_access

                record_access(user, path=request.path, query=request.GET)
        except Exception:  # pragma: no cover - record_access already guards
            logger.exception("activity tracking middleware failed")
        return response
