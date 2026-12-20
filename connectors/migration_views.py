"""Migration ETL import API (T-CUT-01 / D2)."""
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from core_platform.rbac import require_perm, Permission
from connectors.etl import MigrationImportService
from core_platform.audit import AuditLogger


class MigrationImportView(APIView):
    """
    POST /api/migration/import/ {courses, users, offerings, enrollments, scores, grade_records}

    Additive and idempotent; produces a reconciliation report. Never deletes.
    """

    @require_perm(Permission.COURSE_EDIT)
    def post(self, request):
        service = MigrationImportService()
        try:
            report = service.import_all(request.data)
        except Exception as exc:
            return Response({"detail": str(exc)},
                            status=status.HTTP_400_BAD_REQUEST)
        try:
            AuditLogger().log(
                actor=request.user,
                action="migration.import_run",
                target_type="migration",
                target_id=None,
                metadata=report.get("summary", {}),
            )
        except Exception:
            pass
        return Response(report)
