"""
Last-access recording (P2 item 9).

One entry point, :func:`record_access`, called by
``academic.middleware.ActivityTrackingMiddleware`` for authenticated API
requests. Two efficiency rules keep it off the hot path:

* **Cache throttle** — after a write, a cache key suppresses any further
  DB work for that user (and that user+offering) for
  ``settings.ACTIVITY_TRACKING_THROTTLE_SECONDS`` (default 300 s). The
  common case is one cache read per request and no queries at all.
* **Conditional update** — even on a cache miss (cold cache, second
  worker), the UPDATE only lands when ``last_access_at`` is older than
  the throttle window, so concurrent workers cannot stampede writes.

Course attribution: the offering is resolved from the URL/query shape
the frontend actually uses (``/api/offerings/<id>/…``,
``?offering_id=``, ``/api/courses/<offering_id>/attendance/…``,
``/api/courses/<course_id>/…`` → the caller's enrolment/teaching
offering of that course, ``/api/assessments/<id>/…`` → its offering).
A course record is written only when the caller is actually a member
of that offering (enrolled, teaching, or primary instructor) — probing
another course's URL must not fabricate access to it, and staff
analytics reads are excluded so viewing the activity table never
rewrites the numbers it shows.
"""
from __future__ import annotations

import logging
import re
from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.db.models import F
from django.utils import timezone

logger = logging.getLogger(__name__)

DEFAULT_THROTTLE_SECONDS = 300

#: Paths that must never count as activity: auth plumbing (a CSRF fetch
#: is not engagement) and the analytics surfaces themselves.
_EXCLUDED_PREFIXES = ("/api/auth/",)
_EXCLUDED_SUBSTRINGS = ("/analytics/", "/analytics?")
_EXCLUDED_EXACT = {"/api/analytics/"}

_OFFERING_PATH = re.compile(r"^/api/offerings/(\d+)(?:/|$)")
_COURSE_ATTENDANCE_PATH = re.compile(r"^/api/courses/(\d+)/attendance(?:/|$)")
_COURSE_PATH = re.compile(r"^/api/courses/(\d+)(?:/|$)")
_ASSESSMENT_PATH = re.compile(r"^/api/assessments/(\d+)(?:/|$)")


def throttle_seconds() -> int:
    return int(getattr(settings, "ACTIVITY_TRACKING_THROTTLE_SECONDS",
                       DEFAULT_THROTTLE_SECONDS))


def _is_trackable_path(path: str) -> bool:
    if not path.startswith("/api/"):
        return False
    if path in _EXCLUDED_EXACT:
        return False
    if any(path.startswith(p) for p in _EXCLUDED_PREFIXES):
        return False
    if any(s in path for s in _EXCLUDED_SUBSTRINGS):
        return False
    return True


def resolve_offering_id(user, path: str, query) -> int | None:
    """Best-effort offering attribution for one API request, or None."""
    for pattern in (_OFFERING_PATH, _COURSE_ATTENDANCE_PATH):
        match = pattern.match(path)
        if match:
            return int(match.group(1))
    for key in ("offering_id", "course_offering", "offering"):
        value = query.get(key) if query is not None else None
        if value and str(value).isdigit():
            return int(value)
    match = _ASSESSMENT_PATH.match(path)
    if match:
        from assessment.models import Assessment

        return (
            Assessment.objects.filter(pk=int(match.group(1)))
            .values_list("course_offering_id", flat=True)
            .first()
        )
    match = _COURSE_PATH.match(path)
    if match:
        return _offering_for_course(user, int(match.group(1)))
    course_id = query.get("course_id") if query is not None else None
    if course_id and str(course_id).isdigit():
        return _offering_for_course(user, int(course_id))
    return None


def _offering_for_course(user, course_id: int) -> int | None:
    """The caller's offering of a course: enrolment first, then teaching."""
    from academic.models import CourseOffering, Enrollment
    from academic.models.teaching import TeachingAssignment

    offering_id = (
        Enrollment.objects.filter(
            student_id=user.id, course_offering__course_id=course_id,
            status__in=["active", "incomplete", "completed"],
        )
        .order_by("-enrolled_at")
        .values_list("course_offering_id", flat=True)
        .first()
    )
    if offering_id:
        return offering_id
    offering_id = (
        TeachingAssignment.objects.filter(
            user_id=user.id, offering__course_id=course_id,
        )
        .values_list("offering_id", flat=True)
        .first()
    )
    if offering_id:
        return offering_id
    return (
        CourseOffering.objects.filter(course_id=course_id, instructor_id=user.id)
        .values_list("id", flat=True)
        .first()
    )


def _is_offering_member(user, offering_id: int) -> bool:
    from academic.models import CourseOffering, Enrollment
    from academic.models.teaching import TeachingAssignment

    if Enrollment.objects.filter(
        student_id=user.id, course_offering_id=offering_id,
        status__in=["active", "incomplete", "completed"],
    ).exists():
        return True
    if TeachingAssignment.objects.filter(
        user_id=user.id, offering_id=offering_id,
    ).exists():
        return True
    return CourseOffering.objects.filter(
        pk=offering_id, instructor_id=user.id,
    ).exists()


def _touch(model, lookup: dict, now, window_start) -> bool:
    """Create or conditionally advance one last-access row.

    Returns True when a write happened. The conditional UPDATE is the
    cross-worker throttle; ``access_count`` therefore counts throttle
    buckets, documented on the models.
    """
    updated = model.objects.filter(
        **lookup, last_access_at__lt=window_start,
    ).update(last_access_at=now, access_count=F("access_count") + 1)
    if updated:
        return True
    if model.objects.filter(**lookup).exists():
        return False  # inside the throttle window
    try:
        model.objects.create(
            **lookup, first_access_at=now, last_access_at=now, access_count=1,
        )
    except Exception:  # concurrent create won the race; row exists now
        logger.debug("activity row create raced for %s", lookup, exc_info=True)
        return False
    return True


def record_access(user, *, path: str = "", query=None, now=None) -> dict:
    """Record platform (+ per-course) last access for ``user``.

    Never raises: instrumentation must not break the request it rides
    on. Returns what was written, for tests and diagnostics.
    """
    result = {"user": False, "offering_id": None, "course": False}
    if user is None or not getattr(user, "is_authenticated", False):
        return result
    if path and not _is_trackable_path(path):
        return result
    now = now or timezone.now()
    throttle = throttle_seconds()
    window_start = now - timedelta(seconds=throttle)
    try:
        from academic.models.activity_tracking import (
            CourseAccessRecord,
            UserActivity,
        )

        user_key = f"activity-track:user:{user.id}"
        if not cache.get(user_key):
            result["user"] = _touch(UserActivity, {"user_id": user.id}, now, window_start)
            cache.set(user_key, 1, timeout=throttle)

        offering_id = resolve_offering_id(user, path, query) if path else None
        if offering_id:
            result["offering_id"] = offering_id
            course_key = f"activity-track:course:{user.id}:{offering_id}"
            if not cache.get(course_key):
                if _is_offering_member(user, offering_id):
                    result["course"] = _touch(
                        CourseAccessRecord,
                        {"user_id": user.id, "offering_id": offering_id},
                        now, window_start,
                    )
                cache.set(course_key, 1, timeout=throttle)
    except Exception:
        logger.exception("activity tracking failed for user %s", getattr(user, "id", None))
    return result
