"""
DRF enforcement of per-course membership.

See ``academic.services.course_access`` for why the system permission layer
alone is not enough: ``COURSE_VIEW`` is held by every student for every
course, so it cannot answer "may you open *this* course".

Two checks, both needed:

  * **Queryset scoping** (:func:`restrict_to_member_courses`) — a list
    without an explicit course parameter returns only the caller's courses,
    so nothing leaks through an unfiltered ``/api/modules/``.
  * **Explicit-scope denial** (:class:`IsCourseMember`) — a list *with*
    ``?course_id=`` / ``?offering_id=`` / ``?module_id=`` naming a course the
    caller does not belong to is a 403, not an empty 200. An empty list
    would tell the caller the course has no content, which is a different
    (and wrong) answer, and would let a client silently render an
    unauthorized view.
"""
from __future__ import annotations

import logging
from typing import Any, Optional

from rest_framework.permissions import BasePermission

from academic.services.course_access import (
    accessible_course_ids,
    can_view_course_content,
    course_access,
    course_id_for_offering,
)

logger = logging.getLogger(__name__)


# ── Resolving "which course is this request about?" ────────────────────────

#: Query params that name a course, in the order a request is likely to
#: carry them. Each maps to a resolver returning a course id or None.
def _course_id_from_params(params: dict) -> Optional[int]:
    course_id = params.get("course_id") or params.get("course")
    if course_id:
        try:
            return int(course_id)
        except (TypeError, ValueError):
            return None

    offering_id = (
        params.get("offering_id") or params.get("course_offering")
        or params.get("offering")
    )
    if offering_id:
        try:
            return course_id_for_offering(int(offering_id))
        except (TypeError, ValueError):
            return None

    module_id = params.get("module_id") or params.get("module")
    if module_id:
        from academic.models.course import CourseModule

        return (
            CourseModule.objects.filter(id=module_id)
            .values_list("course_id", flat=True)
            .first()
        )

    # Scores name no offering or module, only the graded component. Without
    # this a POST /api/score-entries/ {"component": N} could not be resolved
    # to a course, and require_course_perm would have to fail closed.
    component_id = params.get("component_id") or params.get("component")
    if component_id:
        from academic.models.gradebook import AssessmentComponent

        return (
            AssessmentComponent.objects.filter(id=component_id)
            .values_list("course_offering__course_id", flat=True)
            .first()
        )

    # Phase 4 content resources: a folder or book names its course directly.
    folder_id = params.get("folder_id") or params.get("folder")
    if folder_id:
        from academic.models import CourseFolder

        return (
            CourseFolder.objects.filter(id=folder_id)
            .values_list("course_id", flat=True)
            .first()
        )
    book_id = params.get("book_id") or params.get("book")
    if book_id:
        from academic.models import CourseBook

        return (
            CourseBook.objects.filter(id=book_id)
            .values_list("course_id", flat=True)
            .first()
        )
    return None


def _course_id_from_body(request) -> Optional[int]:
    """Resolve the course a write targets from the request payload.

    Only for unsafe methods, and only when the serializer field is present:
    a PATCH that changes only a title names no course, and the object-level
    check (has_object_permission) covers that case.
    """
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return None
    data = getattr(request, "data", None)
    if not isinstance(data, dict):
        return None
    return _course_id_from_params(data)


def _course_id_from_object(obj: Any) -> Optional[int]:
    """Best-effort: find the course a model instance belongs to.

    Walks the shapes the gated viewsets actually use rather than guessing at
    a generic relation: Course.course, CourseModule.course,
    ContentItem.module.course, Announcement.course_offering.course,
    ScoreEntry.component.course_offering.course.
    """
    if obj is None:
        return None
    course = getattr(obj, "course", None)
    if course is not None:
        return getattr(course, "id", None)
    for attr in ("module", "component"):
        parent = getattr(obj, attr, None)
        if parent is not None:
            found = _course_id_from_object(parent)
            if found is not None:
                return found
    for attr in ("course_offering", "offering"):
        offering = getattr(obj, attr, None)
        if offering is not None:
            found = _course_id_from_object(offering)
            if found is not None:
                return found
    return None


class IsCourseMember(BasePermission):
    """Deny access to a course's records unless the user belongs to it.

    Applied alongside ``@require_perm`` rather than instead of it: the
    permission check answers "is this the kind of thing your role does",
    this answers "is this course yours".
    """

    message = "You do not have access to this course."

    def has_permission(self, request, view) -> bool:
        course_id = _course_id_from_params(dict(request.query_params.items()))
        if course_id is None:
            # A write names its course in the *body*, not the query string.
            # Without this, POST /api/modules/ {"course": N} sailed through:
            # the requester's system COURSE_EDIT was enough, and the query
            # params held nothing to check.
            course_id = _course_id_from_body(request)
        if course_id is None:
            # No course named in the request: the queryset scoping in
            # restrict_to_member_courses() decides what is visible, so there
            # is nothing to deny here.
            return True
        return can_view_course_content(request.user, course_id)

    def has_object_permission(self, request, view, obj) -> bool:
        course_id = _course_id_from_object(obj)
        if course_id is None:
            # Not a course-scoped row; nothing to gate here.
            return True
        return can_view_course_content(request.user, course_id)


def restrict_to_member_courses(queryset, user, *, course_lookup: str = "course_id"):
    """Filter ``queryset`` to courses the user belongs to.

    ``course_lookup`` is the ORM path to the course id — ``"course_id"`` for
    a CourseModule, ``"course_offering__course_id"`` for an Announcement.

    An institution-wide role gets the queryset untouched. A user with no
    memberships gets an empty one — never an unfiltered one.
    """
    ids = accessible_course_ids(user)
    if ids is None:
        return queryset
    return queryset.filter(**{f"{course_lookup}__in": ids})


def require_course_perm(*permissions):
    """Decorator: allow an action if the user holds any of ``permissions``
    *for the course this request targets*.

    This is what lets a Student who is CS201's course-level instructor edit
    CS201's modules. ``require_perm`` consults only institution-wide system
    roles, so gating content writes on it would deny exactly the case the
    two-layer role model exists for — and gating it on nothing would let any
    member edit anything.

    Reads are not decorated with this: visibility is already settled by
    :class:`IsCourseMember` plus queryset scoping.
    """
    import functools

    from django.http import JsonResponse

    def decorator(func):
        @functools.wraps(func)
        def wrapper(view, request, *args, **kwargs):
            data = getattr(request, "data", None)
            params = dict(request.query_params.items())
            if isinstance(data, dict):
                # A write names its course in the body.
                params = {**data, **params}
            course_id = _course_id_from_params(params)
            if course_id is None and kwargs.get("pk"):
                obj = None
                try:
                    obj = view.get_queryset().filter(pk=kwargs["pk"]).first()
                except Exception:
                    obj = None
                course_id = _course_id_from_object(obj)
            if course_id is None:
                return JsonResponse(
                    {"error": "forbidden",
                     "detail": "Could not determine which course this "
                               "request targets."},
                    status=403,
                )
            access = course_access(request.user, course_id)
            if not any(access.can(p) for p in permissions):
                return JsonResponse(
                    {"error": "forbidden",
                     "detail": "Your role in this course does not grant "
                               f"{[p.value for p in permissions]}."},
                    status=403,
                )
            return func(view, request, *args, **kwargs)

        return wrapper

    return decorator


# ── Course-scoped permission checks for the finer-grained tabs ─────────────

def require_course_permission(request, course_id: int, permission) -> bool:
    """Does the requester hold ``permission`` *for this course*?

    Uses the union of their course roles and system roles as resolved by
    :func:`course_access`, so a course-level `grader` can open the gradebook
    of the course they grade but not of any other.
    """
    access = course_access(request.user, course_id)
    return access.can(permission)
