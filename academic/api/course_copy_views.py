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

Only teaching staff of the source offering (or tenant admins) may copy.
"""

from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from academic.models import Course, CourseOffering, Term
from core_platform.rbac import Permission, require_perm
from academic.services.course_copy_service import copy_course


class CourseCopyViewSet(viewsets.GenericViewSet):
    """Duplicate a course offering's structure into a new term/section."""

    permission_classes = [IsAuthenticated]

    @action(detail=False, methods=["post"], url_path="")
    @require_perm(Permission.COURSE_CREATE)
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
        if user.role != "tenant_admin" and not _is_offering_staff(user, source):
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
            new_offering, result = copy_course(
                source_offering=source,
                target_term=term,
                section=request.data.get("section") or "",
                target_course=target_course,
                actor=user,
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
                "warnings": result.warnings,
            },
            status=status.HTTP_201_CREATED,
        )


def _is_offering_staff(user, offering) -> bool:
    from academic.services.chat_service import is_offering_staff

    return is_offering_staff(user, offering)
