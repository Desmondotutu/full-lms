"""Originality API (T-OC-01).

Own module so the ``originality`` plugin can gate its routes (Phase 2.2).

- POST /api/originality/check_attempt/     run a check for an attempt
- POST /api/originality/check_submission/  run a check for an assignment
                                           submission (P0c)
- GET  /api/originality/?attempt=…         list reports
- GET  /api/originality/?submission=…      list reports
"""
from django.core.exceptions import ValidationError
from django.db.models import Q
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from academic.api.phase_e_views import _audit
from academic.models import OriginalityReport
from academic.services.originality_service import (
    check_assignment_submission,
    check_attempt,
)
from core_platform.rbac import Permission, require_perm


def _report_payload(report):
    return {
        "id": report.id,
        "attempt": report.attempt_id,
        "assignment_submission": report.assignment_submission_id,
        "provider": report.provider,
        "status": report.status,
        "similarity_score": report.similarity_score,
        "matches": report.matches,
        "report_url": report.report_url,
        "checked_at": report.checked_at,
        "created_at": report.created_at,
    }


class OriginalityViewSet(viewsets.ViewSet):
    """
    Originality checks (row #34).

    POST /api/originality/check_attempt/     {attempt_id, provider?}
    POST /api/originality/check_submission/  {submission_id, provider?}
    GET  /api/originality/?attempt=…         reports for an attempt
    GET  /api/originality/?submission=…      reports for a submission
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
            return Response(
                {"detail": exc.messages}, status=status.HTTP_400_BAD_REQUEST
            )
        _audit(request.user, "originality.checked", attempt,
               {"provider": provider, "score": str(report.similarity_score)})
        return Response(_report_payload(report))

    @require_perm(Permission.GRADEBOOK_EDIT)
    @action(detail=False, methods=["post"], url_path="check_submission")
    def check_submission_view(self, request):
        from academic.models import AssignmentSubmission

        submission_id = request.data.get("submission_id")
        submission = AssignmentSubmission.objects.filter(
            pk=submission_id,
        ).first()
        if submission is None:
            return Response({"detail": "Not found."}, status=404)
        provider = request.data.get("provider", "internal")
        try:
            report = check_assignment_submission(
                submission, provider_name=provider,
            )
        except ValidationError as exc:
            return Response(
                {"detail": exc.messages}, status=status.HTTP_400_BAD_REQUEST
            )
        _audit(request.user, "originality.checked", submission,
               {"provider": provider, "score": str(report.similarity_score)})
        return Response(_report_payload(report))

    @require_perm(Permission.GRADEBOOK_VIEW)
    def list(self, request):
        attempt_id = request.query_params.get("attempt")
        submission_id = request.query_params.get("submission")
        qs = OriginalityReport.objects.all()
        if attempt_id:
            qs = qs.filter(attempt_id=attempt_id)
        if submission_id:
            qs = qs.filter(assignment_submission_id=submission_id)
        # students may see their own reports; staff see their courses'
        if request.user.role != "institution_admin":
            qs = qs.filter(
                Q(attempt__assessment__course_offering__instructor=request.user)
                | Q(attempt__student=request.user)
                | Q(assignment_submission__assignment__offering__instructor=request.user)
                | Q(assignment_submission__student=request.user)
            )
        return Response([_report_payload(r) for r in qs[:100]])
