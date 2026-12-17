"""
Bulk Import ViewSet — exposes BulkStudentImporter via REST API.
"""

from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from academic.services.bulk_import import BulkStudentImporter
from core_platform.api import rate_limit
from core_platform.rbac import Permission, require_perm


class BulkImportViewSet(viewsets.ViewSet):
    """Bulk operations: student CSV import."""

    @action(detail=False, methods=["post"])
    @require_perm(Permission.TENANT_MANAGE_USERS)
    @rate_limit("file_upload")
    def students(self, request):
        """POST /api/bulk-import/students/ — import students from CSV.

        Required form fields: file (CSV), offering_id (int)
        CSV columns: email (required), first_name, last_name, staff_id
        """
        file_obj = request.FILES.get("file")
        if not file_obj:
            return Response(
                {"detail": "CSV file is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        offering_id = request.data.get("offering_id")
        if not offering_id:
            return Response(
                {"detail": "offering_id is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        from django.shortcuts import get_object_or_404

        from academic.models import CourseOffering

        offering = get_object_or_404(CourseOffering, id=offering_id)

        importer = BulkStudentImporter()
        result = importer.import_from_csv(
            file_obj=file_obj,
            course_offering=offering,
            actor=request.user,
        )

        return Response(
            {
                "total_rows": result.total_rows,
                "success_count": result.success_count,
                "error_count": result.error_count,
                "errors": result.errors,
                "created_user_ids": result.created_user_ids,
                "created_enrollment_ids": result.created_enrollment_ids,
            },
            status=status.HTTP_201_CREATED if result.success_count else status.HTTP_200_OK,
        )
