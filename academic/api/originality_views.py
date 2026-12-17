"""Originality API (T-OC-01).

Own module so the ``originality`` plugin can gate its routes (Phase 2.2).

- POST /api/originality/check_attempt/  run a check for an attempt
- GET  /api/originality/?attempt=…      list reports
"""

from django.core.exceptions import ValidationError
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from academic.api.phase_e_views import _audit
from academic.models import OriginalityReport
from academic.services.originality_service import check_attempt
from core_platform.rbac import Permission, require_perm


class OriginalityViewSet(viewsets.ViewSet):
    """
    Originality checks (row #34).

    POST /api/originality/check_attempt/  {attempt_id, provider?}
    GET  /api/originality/?attempt=…      reports for an attempt
    """

    @require_perm(Permission.GRADEBOOK_EDIT)
    @action(detail=False, methods=["post"], url_path="check_attempt")
    def check_attempt_view(self, request):
        from assessment.models import AssessmentAttempt

        attempt_id = request.data.get("attempt_id")
        attempt = AssessmentAttempt.objects.filter(pk=attempt_id).first()
        if attempt is None:
            return Response({"detail": "Not found."}, status=404)
        provider = request.data.get("provider", "internal")
        try:
            report = check_attempt(attempt, provider_name=provider)
        except ValidationError as exc:
            return Response({"detail": exc.messages}, status=status.HTTP_400_BAD_REQUEST)
        _audit(
            request.user,
            "originality.checked",
            attempt,
            {"provider": provider, "score": str(report.similarity_score)},
        )
        return Response(
            {
                "id": report.id,
                "provider": report.provider,
                "status": report.status,
                "similarity_score": report.similarity_score,
                "matches": report.matches,
            }
        )

    @require_perm(Permission.GRADEBOOK_VIEW)
    def list(self, request):
        attempt_id = request.query_params.get("attempt")
        qs = OriginalityReport.objects.all()
        if attempt_id:
            qs = qs.filter(attempt_id=attempt_id)
        # students may see their own reports; staff see their courses'
        if request.user.role != "institution_admin":
            qs = qs.filter(
                attempt__assessment__course_offering__instructor=request.user,
            ) | qs.filter(attempt__student=request.user)
        return Response(
            [
                {
                    "id": r.id,
                    "attempt": r.attempt_id,
                    "provider": r.provider,
                    "status": r.status,
                    "similarity_score": r.similarity_score,
                    "report_url": r.report_url,
                }
                for r in qs[:100]
            ]
        )
