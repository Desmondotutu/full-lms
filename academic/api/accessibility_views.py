"""
Accessibility API — Ally-style content accessibility checks and
alternative-format inventories (docs/compare/blackboard-gap-analysis.md
row #23; docs/lms-upgrade/PHASE-1-FOUNDATION.md Sprint 6 task 3).

Endpoints (mounted under ``api/`` in flexicash/tenant_urls.py):
  POST /api/content/accessibility-check/
      {content_item_id, check_type?} → runs the check, persists an
      immutable ContentAccessibilityReport, returns it. Course staff
      only; every run is audited.
  GET  /api/content/accessibility-check/?content_item_id=<id>
      → the latest report for the item (staff and enrolled students).
  GET  /api/content/{id}/alternative-formats/
      → Ally-style alternative-format inventory for the item
      (staff and enrolled students).
"""
import logging

from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from core_platform.rbac import Permission, require_perm
from academic.models import ContentAccessibilityReport, ContentItem
from academic.services import accessibility_service
from academic.services import content_delivery_service as cds

logger = logging.getLogger(__name__)


def _serialize_report(report: ContentAccessibilityReport) -> dict:
    checker = None
    if report.checked_by_id:
        checker = (
            report.checked_by.get_full_name() or report.checked_by.email
        )
    return {
        "id": report.id,
        "content_item": report.content_item_id,
        "check_type": report.check_type,
        "score": report.score,
        "issues": report.issues,
        "suggestions": report.suggestions,
        "checked_at": report.checked_at,
        "checked_by": report.checked_by_id,
        "checked_by_name": checker,
        "has_errors": report.has_errors,
        "error_count": report.error_count,
        "warning_count": report.warning_count,
    }


def _can_view_content(user, item) -> bool:
    """Course staff or an actively enrolled student."""
    if cds.is_course_staff(user, item.module.course):
        return True
    return cds._active_enrollment(user, item.module.course) is not None


def _audit(*, actor, action, target_type, target_id, metadata=None):
    from core_platform.audit import AuditLogger

    try:
        AuditLogger().log(
            actor=actor,
            action=action,
            target_type=target_type,
            target_id=target_id,
            metadata=metadata or {},
        )
    except Exception:
        logger.debug("audit log failed for %s", action, exc_info=True)


class AccessibilityCheckView(APIView):
    """
    Run and retrieve content accessibility reports.

    POST /api/content/accessibility-check/
        Body: {content_item_id, check_type?} — course staff only.
    GET  /api/content/accessibility-check/?content_item_id=<id>
        Latest report for the item — staff and enrolled students.
    """

    @require_perm(Permission.COURSE_VIEW)
    def get(self, request, *args, **kwargs):
        item_id = request.query_params.get("content_item_id")
        if not item_id:
            return Response(
                {"detail": "content_item_id query parameter is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        item = get_object_or_404(ContentItem, pk=item_id)
        if not _can_view_content(request.user, item):
            return Response(
                {"detail": "You do not have access to this content item."},
                status=status.HTTP_403_FORBIDDEN,
            )
        report = ContentAccessibilityReport.latest_for(item)
        if report is None:
            return Response(
                {"detail": "No accessibility report for this item yet."},
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response(_serialize_report(report))

    @require_perm(Permission.COURSE_VIEW)
    def post(self, request, *args, **kwargs):
        item_id = request.data.get("content_item_id")
        if item_id is None or item_id == "":
            return Response(
                {"detail": "content_item_id is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            item_id = int(item_id)
        except (TypeError, ValueError):
            return Response(
                {"detail": "content_item_id must be an integer."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        item = get_object_or_404(ContentItem, pk=item_id)

        if not cds.is_course_staff(request.user, item.module.course):
            return Response(
                {"detail": "Only course staff can run accessibility checks."},
                status=status.HTTP_403_FORBIDDEN,
            )

        check_type = request.data.get("check_type")
        if check_type not in (None, "html", "document"):
            return Response(
                {"detail": "check_type must be 'html' or 'document'."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if check_type == "document" and item.content_type != "document":
            return Response(
                {"detail": "Only document-type content items support the "
                           "'document' check."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        result = accessibility_service.check_content_item(
            item, check_type=check_type,
        )
        report = ContentAccessibilityReport.objects.create(
            content_item=item,
            check_type=result["check_type"],
            score=result["score"],
            issues=result["issues"],
            suggestions=result["suggestions"],
            checked_by=request.user,
        )

        _audit(
            actor=request.user,
            action="content.accessibility_checked",
            target_type="content_item",
            target_id=item.id,
            metadata={
                "check_type": result["check_type"],
                "score": result["score"],
                "error_count": report.error_count,
                "warning_count": report.warning_count,
                "report_id": report.id,
            },
        )
        return Response(_serialize_report(report), status=status.HTTP_201_CREATED)


class AlternativeFormatsView(APIView):
    """GET /api/content/{id}/alternative-formats/"""

    @require_perm(Permission.COURSE_VIEW)
    def get(self, request, pk, *args, **kwargs):
        item = get_object_or_404(ContentItem, pk=pk)
        if not _can_view_content(request.user, item):
            return Response(
                {"detail": "You do not have access to this content item."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return Response({
            "content_item": item.id,
            "content_type": item.content_type,
            "title": item.title,
            "formats": accessibility_service.alternative_formats(item),
        })
