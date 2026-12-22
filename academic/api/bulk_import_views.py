"""
Bulk Import ViewSet — exposes BulkStudentImporter via REST API.
"""
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response

from academic.services.bulk_import import BulkStudentImporter
from core_platform.rbac import require_perm, Permission
from core_platform.api import rate_limit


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

        from academic.models import CourseOffering
        from django.shortcuts import get_object_or_404

        offering = get_object_or_404(CourseOffering, id=offering_id)

        importer = BulkStudentImporter()
        result = importer.import_from_csv(
            file_obj=file_obj,
            course_offering=offering,
            actor=request.user,
        )

        return Response({
            "total_rows": result.total_rows,
            "success_count": result.success_count,
            "error_count": result.error_count,
            "errors": result.errors,
            "created_user_ids": result.created_user_ids,
            "created_enrollment_ids": result.created_enrollment_ids,
        }, status=status.HTTP_201_CREATED if result.success_count else status.HTTP_200_OK)

    @action(detail=False, methods=["post"])
    @require_perm(Permission.COURSE_CREATE)
    @rate_limit("file_upload")
    def courses(self, request):
        """POST /api/bulk-import/courses/ — batch course creation (P3 H5).

        Multipart ``file`` CSV (or JSON ``{"rows": [...]}``). Columns:
        code,title,programme,department,term,section,credits,level,
        description,instructor_email,capacity,status,institution —
        only code+title required; programme/category and program are
        aliases. Idempotent on course code per institution (re-running
        updates); a term column also upserts the offering. Row errors
        are reported individually; valid rows still import.
        """
        from academic.services.batch_course_import import (
            import_courses,
            parse_course_csv,
        )

        upload = request.FILES.get("file")
        if upload is not None:
            try:
                rows = parse_course_csv(upload)
            except ValueError as exc:
                return Response({"file": [str(exc)]},
                                status=status.HTTP_400_BAD_REQUEST)
        elif isinstance(request.data, dict) and request.data.get("rows"):
            rows = request.data["rows"]
            if not isinstance(rows, list):
                return Response({"rows": ["Must be a list of row objects."]},
                                status=status.HTTP_400_BAD_REQUEST)
            # Normalise aliases the same way the CSV parser does.
            rows = [
                {
                    {"program": "programme", "category": "programme"}.get(
                        str(k).strip().lower(), str(k).strip().lower()): v
                    for k, v in (row or {}).items()
                }
                for row in rows
            ]
        else:
            return Response(
                {"detail": "Provide a CSV 'file' upload or a JSON 'rows' list."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not rows:
            return Response({"detail": "No rows to import."},
                            status=status.HTTP_400_BAD_REQUEST)
        if len(rows) > 500:
            return Response({"detail": "Maximum 500 rows per import."},
                            status=status.HTTP_400_BAD_REQUEST)

        result = import_courses(rows, actor=request.user)

        from core_platform.audit import AuditEventAction, AuditLogger

        AuditLogger().log(
            actor=request.user,
            action=AuditEventAction.COURSE_BATCH_IMPORTED,
            target_type="course",
            target_id=f"batch:{result['created_count'] + result['updated_count']}",
            request=request,
            metadata={
                "created": result["created_count"],
                "updated": result["updated_count"],
                "errors": result["error_count"],
            },
        )
        return Response(result, status=status.HTTP_200_OK)
