"""
Per-assessment result print/export — §5.1 scope matrix row
"Per-Assessment Result" (docs/lms-upgrade/Unified_System_Upgrade.md,
PART V / §5.2).

Endpoints (mounted under ``api/`` in flexicash/urls.py):

  GET /api/assessments/{assessment_id}/result/?format=json|pdf
      The caller's own latest result. ``?attempt=N`` selects an
      earlier attempt. Not gated by enrollment — the record is the
      caller's own (see ``AssessmentResultSelfView``).

  GET /api/assessments/{assessment_id}/result/{student_id}/?format=json|pdf
      A named student's result: course staff or a tenant admin
      (``_is_assessment_staff``), or the student themself — which is
      self scope, and is gated by the same release rule as the
      self route.

Formats follow the platform's read-vs-export split (see the attendance
and education-record views): ``json`` is an inline read and draws the
FERPA **read** budget; ``pdf`` is a downloadable document and draws the
**export** budget. The §5.1 row specifies PDF and JSON only — no CSV —
so an unknown format is refused with a 400 naming the supported set.

A student's own result is gated by the existing release rules
(``exception_service.results_visible_to``): an unreleased result is a
403 with the release reason, never a partially-rendered document.
Staff are not gated — the official marked the work. Correct answers and
answer keys are never included in either format; see
``assessment_result_service`` for why that is a whitelist rather than a
filter.
"""

from __future__ import annotations

import logging

from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models.custom_user import CustomUser
from assessment.models import Assessment, AssessmentAttempt
from assessment.services import assessment_result_service as ars
from assessment.services.assessment_result_pdf import (
    render_assessment_result_pdf,
)
from assessment.services.peer_review_service import _is_assessment_staff
from core_platform.api import (
    LenientFormatContentNegotiation,
    check_rate_limit,
    too_many_requests,
)
from core_platform.audit import AuditEventAction, AuditLogger
from core_platform.ferpa_guard import guard_record_access, guard_record_export
from core_platform.rbac import Permission, require_perm

logger = logging.getLogger(__name__)

RESULT_FORMATS = ("json", "pdf")


def _requested_format(request) -> str | None:
    fmt = (request.query_params.get("format") or "json").strip().lower()
    return fmt if fmt in RESULT_FORMATS else None


def _rate_limited(request, limit_key: str):
    """429 when the caller exhausts the bucket, else None.

    Checked before the document is assembled: the limiter must gate
    the work, not just the response. ``check_rate_limit`` is a module
    attribute (not imported inside this function) so callers and tests
    can patch it here.
    """
    allowed, retry_after = check_rate_limit(request, limit_key)
    if not allowed:
        return too_many_requests(
            retry_after=retry_after,
            detail=(
                "Assessment result rate limit exceeded for "
                f"'{limit_key}'. Retry after {retry_after}s."
            ),
        )
    return None


def _audit(*, actor, action, target_id, metadata):
    """Audit an access/export; logging must never break the read."""
    try:
        AuditLogger().log(
            actor=actor,
            action=action,
            target_type="user",
            target_id=target_id,
            metadata=metadata,
        )
    except Exception:
        logger.debug("audit log failed for %s", action, exc_info=True)


def _can_view_result(user, assessment, student) -> bool:
    """Self, or assessment staff (primary instructor, teaching role,
    tenant admin)."""
    if user.id == student.id:
        return True
    return _is_assessment_staff(user, assessment)


def _attempt_selection(request):
    """Parse ?attempt=N → (attempt_number | None, error_message).

    ``None`` means "the caller's latest attempt"; a non-numeric value
    is a 400 rather than a silent fallback to latest, so a typo in the
    SPA cannot show a student a different attempt than they asked for.
    """
    raw = request.query_params.get("attempt")
    if raw is None or raw == "":
        return None, None
    try:
        return int(raw), None
    except (TypeError, ValueError):
        return None, "attempt must be an integer."


class AssessmentResultMixin:
    """Shared resolution + FERPA pipeline for both result routes."""

    content_negotiation_class = LenientFormatContentNegotiation

    def _preflight(self, request):
        """Validate the format and spend the render budget first.

        Returns ``(error_response, record_format)`` — one of the two
        is always set. Both checks run before any model lookup, so an
        exhausted or malformed caller costs no queries and learns
        nothing about which ids exist (the answer is the same 429/400
        either way).

        A bad format is refused *before* the limiter is consulted:
        a client-error response is not load, so it must not consume
        the render budget.
        """
        record_format = _requested_format(request)
        if record_format is None:
            return Response(
                {"detail": f"Unsupported format. Use ?format={{{'|'.join(RESULT_FORMATS)}}}."},
                status=status.HTTP_400_BAD_REQUEST,
            ), None
        limited = _rate_limited(request, "assessment_result")
        if limited:
            return limited, None
        return None, record_format

    def _handle(self, request, assessment, student, *, scope, record_format):
        if not _can_view_result(request.user, assessment, student):
            return Response(
                {
                    "detail": "You do not have a legitimate educational "
                    "interest in this student's results."
                },
                status=status.HTTP_403_FORBIDDEN,
            )

        attempt_number, attempt_error = _attempt_selection(request)
        if attempt_error:
            return Response(
                {"detail": attempt_error},
                status=status.HTTP_400_BAD_REQUEST,
            )
        attempt = None
        if attempt_number is not None:
            attempt = AssessmentAttempt.objects.filter(
                assessment=assessment,
                student=student,
                attempt_number=attempt_number,
            ).first()
            if attempt is None:
                return Response(
                    {
                        "detail": f"No attempt #{attempt_number} for this "
                        "student on this assessment."
                    },
                    status=status.HTTP_404_NOT_FOUND,
                )

        try:
            document = ars.build_assessment_result(
                assessment=assessment,
                student=student,
                requester=request.user,
                attempt=attempt,
            )
        except ars.ResultNotReleased as exc:
            # Denied reads are still audited — a burst of rejected
            # result requests is itself signal (runbook §3).
            _audit(
                actor=request.user,
                action=AuditEventAction.USER_RECORD_ACCESSED,
                target_id=student.id,
                metadata={
                    "record_type": "assessment_result",
                    "scope": scope,
                    "format": record_format,
                    "assessment_id": assessment.id,
                    "denied": "results_not_released",
                    "reason": exc.reason,
                },
            )
            return Response(
                {"detail": exc.reason},
                status=status.HTTP_403_FORBIDDEN,
            )
        except LookupError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)

        if record_format == "json":
            frequency = guard_record_access(request.user, student, request)
            _audit(
                actor=request.user,
                action=AuditEventAction.USER_RECORD_ACCESSED,
                target_id=student.id,
                metadata={
                    "record_type": "assessment_result",
                    "scope": scope,
                    "format": "json",
                    "assessment_id": assessment.id,
                    "attempt_id": document["attempt"]["attempt_id"],
                    "viewer_role": getattr(request.user, "role", None),
                    "access_frequency": frequency,
                },
            )
            return Response(document)

        burst = guard_record_export(request.user, student, request)
        _audit(
            actor=request.user,
            action=AuditEventAction.EDUCATION_RECORD_EXPORTED,
            target_id=student.id,
            metadata={
                "record_type": "assessment_result",
                "scope": scope,
                "format": "pdf",
                "assessment_id": assessment.id,
                "attempt_id": document["attempt"]["attempt_id"],
                "viewer_role": getattr(request.user, "role", None),
                "export_frequency": burst,
            },
        )
        return self._pdf(document, assessment, student)

    def _pdf(self, document, assessment, student):
        try:
            pdf_bytes = render_assessment_result_pdf(document)
        except Exception:
            logger.exception(
                "assessment result PDF rendering failed for %s on %s",
                student.id,
                assessment.id,
            )
            return Response(
                {"detail": "Assessment result PDF generation failed."},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )
        response = HttpResponse(pdf_bytes, content_type="application/pdf")
        response["Content-Disposition"] = (
            f'attachment; filename="result-{assessment.id}-{student.id}.pdf"'
        )
        return response


class AssessmentResultSelfView(AssessmentResultMixin, APIView):
    """GET /api/assessments/{assessment_id}/result/ — caller's own.

    No enrollment check: the subject of this record *is* the caller,
    so there is no third-party disclosure to guard against. FERPA
    gives a student access to their own education record whether or
    not they are still enrolled in the course, and the same result is
    reachable through the staff route with the caller's own id — a
    stricter rule here would be bypassable, not protective. What
    *does* gate this route is the release rule in the service, plus
    the fact that a caller with no attempt gets a 404.
    """

    @require_perm(Permission.ASSESSMENT_VIEW)
    def get(self, request, assessment_id, *args, **kwargs):
        error, record_format = self._preflight(request)
        if error:
            return error
        assessment = get_object_or_404(Assessment, pk=assessment_id)
        return self._handle(
            request, assessment, request.user, scope="self", record_format=record_format
        )


class AssessmentResultStudentView(AssessmentResultMixin, APIView):
    """GET /api/assessments/{assessment_id}/result/{student_id}/."""

    @require_perm(Permission.ASSESSMENT_VIEW)
    def get(self, request, assessment_id, student_id, *args, **kwargs):
        error, record_format = self._preflight(request)
        if error:
            return error
        assessment = get_object_or_404(Assessment, pk=assessment_id)
        student = get_object_or_404(CustomUser, id=student_id)
        scope = "self" if request.user.id == student.id else "staff"
        return self._handle(request, assessment, student, scope=scope, record_format=record_format)
