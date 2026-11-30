"""Course export / archive API (T-BB-12)."""
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from core_platform.rbac import require_perm, Permission
from academic.services.course_access import can_view_course_content
from core_platform.audit import AuditLogger
from academic.models import Course
from academic.services.course_export_service import (
    export_course,
    export_course_zip,
)

import logging
logger = logging.getLogger(__name__)


class CourseExportView(APIView):
    """
    GET /api/courses/{course_id}/export/?scope=content|archive&as=json|zip
    """

    @require_perm(Permission.COURSE_VIEW)
    def get(self, request, course_id):
        course = get_object_or_404(Course, pk=course_id)
        if not can_view_course_content(request.user, course_id):
            return Response(
                {"detail": "You do not have access to this course."},
                status=status.HTTP_403_FORBIDDEN,
            )
        scope = request.query_params.get("scope", "content")
        if scope not in ("content", "archive"):
            return Response({"detail": "scope must be 'content' or 'archive'."},
                            status=status.HTTP_400_BAD_REQUEST)
        fmt = request.query_params.get("as", "json")

        try:
            if fmt == "zip":
                payload = export_course_zip(course, scope=scope)
                resp = HttpResponse(payload, content_type="application/zip")
                resp["Content-Disposition"] = (
                    f'attachment; filename="course_{course.code}_export.zip"'
                )
            else:
                payload = export_course(course, scope=scope)
                resp = Response(payload)
        except ValueError as exc:
            return Response({"detail": str(exc)},
                            status=status.HTTP_400_BAD_REQUEST)

        try:
            AuditLogger().log(
                actor=request.user,
                action="course.exported",
                target_type="course",
                target_id=course.id,
                metadata={"scope": scope, "format": fmt},
            )
        except Exception:
            logger.debug("course export audit failed", exc_info=True)
        return resp
