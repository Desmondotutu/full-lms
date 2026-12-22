"""
Course copy API (TG-6.2).

POST /api/course-copy/
    {
        "source_offering": 12,
        "target_term": 3,
        "section": "02",          # optional, defaults to source section
        "target_course": 7        # optional, defaults to source course
    }
→ 201 with the new offering id and a copy summary.

Two authorities are needed, and they are different things:

* **staff of the source offering** (or an institution-wide admin) — you
  cannot duplicate a course you do not teach;
* **edit rights on the target course** — but only when the copy crosses into
  a different course, because then it writes modules and content items into
  that course.

Creating the new *section* is not creating a catalogue course: the Course row
already exists. That is why this endpoint is gated on ``COURSE_EDIT`` rather
than ``COURSE_CREATE`` — a course's teachers roll their sections over into
new terms without being able to add courses to the institution's catalogue
(see :func:`academic.services.course_access.can_create_courses`, which is what
``/api/courses/`` POST consults).
"""

from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from academic.models import Course, CourseOffering, Term
from core_platform.rbac import Permission, require_perm
from academic.services.course_access import course_access
from academic.services.course_copy_service import copy_course


class CourseCopyViewSet(viewsets.GenericViewSet):
    """Duplicate a course offering's structure into a new term/section."""

    permission_classes = [IsAuthenticated]

    @action(detail=False, methods=["post"], url_path="")
    @require_perm(Permission.COURSE_EDIT)
    def copy(self, request):
        source_id = request.data.get("source_offering")
        term_id = request.data.get("target_term")
        if not source_id or not term_id:
            return Response(
                {"detail": "source_offering and target_term are required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        source = get_object_or_404(
            CourseOffering.objects.select_related("course", "term"),
            pk=source_id,
        )
        term = get_object_or_404(Term, pk=term_id)

        user = request.user
        if user.role != "institution_admin" and not _is_offering_staff(user, source):
            return Response(
                {"detail": "Only teaching staff of this offering can copy it."},
                status=status.HTTP_403_FORBIDDEN,
            )

        try:
            target_course = None
            if request.data.get("target_course"):
                target_course = get_object_or_404(
                    Course, pk=request.data["target_course"]
                )
            if (
                target_course is not None
                and target_course.id != source.course_id
                and not _may_edit_course(user, target_course)
            ):
                # Copying across courses writes content into a course the
                # caller may not belong to. Their standing in the *source*
                # says nothing about the destination.
                return Response(
                    {"detail": "You are not a member of the target course, "
                               "so its content cannot be written to."},
                    status=status.HTTP_403_FORBIDDEN,
                )
            # Suggested-feature 4.2: shift_dates (default True) aligns dated
            # content to the target term; shift_days overrides the offset.
            shift_dates = request.data.get("shift_dates", True)
            if isinstance(shift_dates, str):
                shift_dates = shift_dates.lower() not in ("false", "0", "no")
            raw_shift_days = request.data.get("shift_days")
            shift_days = int(raw_shift_days) if raw_shift_days not in (None, "") else None
            new_offering, result = copy_course(
                source_offering=source,
                target_term=term,
                section=request.data.get("section") or "",
                target_course=target_course,
                actor=user,
                shift_dates=bool(shift_dates),
                shift_days=shift_days,
            )
        except ValidationError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            {
                "detail": "Course copied successfully.",
                "new_offering_id": new_offering.id,
                "new_offering": str(new_offering),
                "modules_copied": result.modules_copied,
                "content_items_copied": result.content_items_copied,
                "assessment_components_copied": result.assessment_components_copied,
                "dates_shifted": result.dates_shifted,
                "warnings": result.warnings,
            },
            status=status.HTTP_201_CREATED,
        )


def _is_offering_staff(user, offering) -> bool:
    from academic.services.chat_service import is_offering_staff

    return is_offering_staff(user, offering)


def _may_edit_course(user, course) -> bool:
    """May this user write content into ``course``?

    Uses the per-course layer, so an instructor of one course can copy into
    another course only if they also teach it (or hold an institution-wide
    admin role). A system COURSE_EDIT grant is deliberately not enough on its
    own — ``require_perm`` above already checked the user is *the kind of
    person* who edits courses; this checks this course is theirs.
    """
    access = course_access(user, course.id)
    return access.can(Permission.COURSE_EDIT) or access.can(
        Permission.CONTENT_BUILD
    )


class ContentCopyViewSet(viewsets.GenericViewSet):
    """Copy selected content between courses (P3 B2, "Copy Content").

    POST /api/content-copy/
        {"source_course": 3, "target_course": 7,
         "module_ids": [11, 12], "content_item_ids": [101]}

    Staff on BOTH courses is required: reading another course's unpublished
    content and writing into the target are both staff acts, and neither
    side's standing implies the other. Visibility is preserved (see
    ``academic.services.content_copy_service``).
    """

    permission_classes = [IsAuthenticated]

    @action(detail=False, methods=["post"], url_path="")
    def copy(self, request):
        from academic.services.content_copy_service import copy_content
        from academic.services.content_delivery_service import is_course_staff

        source_id = request.data.get("source_course")
        target_id = request.data.get("target_course")
        if not source_id or not target_id:
            return Response(
                {"detail": "source_course and target_course are required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        source = get_object_or_404(Course, pk=source_id)
        target = get_object_or_404(Course, pk=target_id)
        if not is_course_staff(request.user, source):
            return Response(
                {"detail": "Only teaching staff of the source course can "
                           "copy its content."},
                status=status.HTTP_403_FORBIDDEN,
            )
        if not is_course_staff(request.user, target):
            return Response(
                {"detail": "Only teaching staff of the target course can "
                           "copy content into it."},
                status=status.HTTP_403_FORBIDDEN,
            )
        try:
            result = copy_content(
                source_course=source,
                target_course=target,
                module_ids=request.data.get("module_ids") or [],
                content_item_ids=request.data.get("content_item_ids") or [],
            )
        except (ValidationError, ValueError, TypeError) as exc:
            detail = exc.messages if isinstance(exc, ValidationError) else [str(exc)]
            return Response(
                {"detail": detail}, status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(
            {
                "detail": "Content copied successfully.",
                "source_course": result.source_course_id,
                "target_course": result.target_course_id,
                "modules_copied": result.modules_copied,
                "content_items_copied": result.content_items_copied,
                "blocks_copied": result.blocks_copied,
                "module_id_map": result.module_id_map,
                "content_item_id_map": result.content_item_id_map,
                "warnings": result.warnings,
            },
            status=status.HTTP_201_CREATED,
        )
