"""
Student education-record export endpoints (FERPA / GDPR §5.1 —
docs/lms-upgrade/Unified_System_Upgrade.md, PART V).

Endpoints (mounted under ``api/`` in flexicash/urls.py):

  GET  /api/student/education-record/
      The caller's own education record, inline. Students see
      their own records; every read is FERPA-access logged.
      ``?format=pdf`` renders the same document as a printable
      PDF (reportlab — weasyprint segfaults in the WSL dev
      environment) instead of inline JSON.
  POST /api/student/education-record/
      Generate a persisted JSON export of the caller's record
      (written to the private privacy_exports/ store shared
      with DSAR exports — core_platform.export_store).
      Audited as ``education_record.exported``.
  GET  /api/students/{student_id}/education-record/
      School-official access to a student's record. Scoped: the
      caller must be a tenant admin or course staff for a course
      the student is enrolled in (legitimate educational interest).
      FERPA-access logged with the viewer's identity. Also serves
      ``?format=pdf``.
"""

import logging

from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from academic.models import Enrollment
from academic.services import content_delivery_service as cds
from academic.services import education_record_service as ers
from academic.services.education_record_pdf import (
    render_education_record_pdf,
)
from accounts.models.custom_user import CustomUser
from core_platform.api import (
    LenientFormatContentNegotiation,
    check_rate_limit,
    too_many_requests,
)
from core_platform.audit import AuditEventAction, AuditLogger
from core_platform.ferpa_guard import (
    guard_record_access,
    guard_record_export,
)
from core_platform.rbac import Permission, has_permission, require_perm

logger = logging.getLogger(__name__)

RECORD_FORMATS = ("json", "pdf")


def _requested_format(request):
    """Negotiate the response format from ?format=.

    Returns 'json' (default), 'pdf', or None when the caller
    asked for an unsupported format (the view answers 400).
    """
    fmt = request.query_params.get("format") or "json"
    fmt = fmt.strip().lower()
    return fmt if fmt in RECORD_FORMATS else None


def _pdf_response(document, student):
    """Render the record as a printable PDF attachment.

    Rendering happens after the FERPA access guard and audit
    logging in the view, so a failed render never bypasses the
    access controls — and a successful one is still logged.
    """
    try:
        pdf_bytes = render_education_record_pdf(document)
    except Exception:
        logger.exception(
            "education record PDF rendering failed for %s",
            student.id,
        )
        return Response(
            {"detail": "Education record PDF generation failed."},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )
    response = HttpResponse(pdf_bytes, content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="education-record-{student.id}.pdf"'
    return response


def _rate_limited(request, limit_key: str):
    """429 response when the caller exceeds the FERPA bucket,
    else None (checks first — bursts are denied before any
    record data is assembled)."""
    allowed, retry_after = check_rate_limit(request, limit_key)
    if not allowed:
        return too_many_requests(
            retry_after=retry_after,
            detail=(
                "Education-record rate limit exceeded for "
                f"'{limit_key}'. Retry after {retry_after}s."
            ),
        )
    return None


def _audit(*, actor, action, target_id, target_type="user", metadata=None):
    """Record an audit event; logging must never break the export.

    ``target_type`` defaults to "user" (a student's record); roster
    documents scoped to an offering pass "course_offering" so the
    audit trail names the right subject.
    """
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


def _can_access_student_record(user, student) -> bool:
    """FERPA school-official check: tenant admin, or course staff
    for a course the student is (or was) enrolled in."""
    if user.id == student.id:
        return True
    if has_permission(user, Permission.TENANT_MANAGE_USERS):
        return True
    student_courses = (
        Enrollment.objects.filter(
            student=student,
        )
        .values_list("course_offering__course", flat=True)
        .distinct()
    )
    return any(cds.is_course_staff(user, course_id) for course_id in student_courses)


class EducationRecordSelfView(APIView):
    """Self-service education-record access for the caller."""

    # ?format=pdf is rendered by the view itself (plain
    # HttpResponse) — unknown formats must reach the view so
    # it can answer 400 instead of DRF's negotiation 404.
    content_negotiation_class = LenientFormatContentNegotiation

    @require_perm(Permission.GRADEBOOK_VIEW)
    def get(self, request, *args, **kwargs):
        """GET /api/student/education-record/ — own record.

        Inline JSON by default; ``?format=pdf`` renders the
        same document as a printable PDF (reportlab).
        """
        record_format = _requested_format(request)
        if record_format is None:
            return Response(
                {"detail": "Unsupported format. Use ?format=json or ?format=pdf."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        limited = _rate_limited(request, "education_record_read")
        if limited:
            return limited
        # Per-student access-frequency logging (FERPA guard):
        # counters ride along on the access audit event below.
        frequency = guard_record_access(request.user, request.user, request)
        document = ers.build_education_record(request.user)
        _audit(
            actor=request.user,
            action=AuditEventAction.USER_RECORD_ACCESSED,
            target_id=request.user.id,
            metadata={
                "record_type": "education_record",
                "scope": "self",
                "format": record_format,
                "courses": len(document["transcript"]),
                "access_frequency": frequency,
            },
        )
        if record_format == "pdf":
            return _pdf_response(document, request.user)
        return Response(document)

    @require_perm(Permission.GRADEBOOK_VIEW)
    def post(self, request, *args, **kwargs):
        """POST /api/student/education-record/ — persisted export."""
        limited = _rate_limited(request, "education_record_export")
        if limited:
            return limited
        burst = guard_record_export(request.user, request.user, request)
        path, summary = ers.export_education_record(request.user)
        _audit(
            actor=request.user,
            action=AuditEventAction.EDUCATION_RECORD_EXPORTED,
            target_id=request.user.id,
            metadata={
                "record_type": "education_record",
                "scope": "self",
                **{k: v for k, v in summary.items() if k != "path"},
                "export_frequency": burst,
            },
        )
        return Response(
            {
                "detail": "Education record export generated.",
                **summary,
            },
            status=status.HTTP_201_CREATED,
        )


class EducationRecordStaffView(APIView):
    """School-official access to a student's education record."""

    # See EducationRecordSelfView — same ?format=pdf handling.
    content_negotiation_class = LenientFormatContentNegotiation

    @require_perm(Permission.GRADEBOOK_VIEW)
    def get(self, request, student_id, *args, **kwargs):
        """GET /api/students/{student_id}/education-record/.

        Inline JSON by default; ``?format=pdf`` renders the
        same document as a printable PDF (reportlab).
        """
        record_format = _requested_format(request)
        if record_format is None:
            return Response(
                {"detail": "Unsupported format. Use ?format=json or ?format=pdf."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        # One bucket across all students (per_endpoint=False) so
        # rotating students cannot bypass the per-user limit.
        limited = _rate_limited(request, "education_record_staff_read")
        if limited:
            return limited
        student = get_object_or_404(CustomUser, id=student_id)
        if not _can_access_student_record(request.user, student):
            return Response(
                {
                    "detail": "You do not have a legitimate educational "
                    "interest in this student's records."
                },
                status=status.HTTP_403_FORBIDDEN,
            )
        frequency = guard_record_access(request.user, student, request)
        document = ers.build_education_record(student)
        _audit(
            actor=request.user,
            action=AuditEventAction.USER_RECORD_ACCESSED,
            target_id=student.id,
            metadata={
                "record_type": "education_record",
                "scope": "staff",
                "format": record_format,
                "viewer_role": request.user.role,
                "courses": len(document["transcript"]),
                "access_frequency": frequency,
            },
        )
        if record_format == "pdf":
            return _pdf_response(document, student)
        return Response(document)


class EducationRecordBatchPdfView(APIView):
    """Async batch PDF pipeline (suggested-feature 3.1).

    POST /api/students/education-record/batch-pdf/
         {"student_ids": [..]}  → 202 {job_id} (renders off-request)
    GET  /api/students/education-record/batch-pdf/?job_id=..
         → job status; download_url when complete.

    Every requested student is FERPA-checked; the job is rejected 403 if any
    id is inaccessible (no partial exports).
    """

    @require_perm(Permission.GRADEBOOK_VIEW)
    def post(self, request):
        from academic.services.pdf_batch_service import create_job
        from academic.services.pdf_batch_tasks import render_pdf_batch

        student_ids = request.data.get("student_ids") or []
        if not isinstance(student_ids, list) or not student_ids:
            return Response(
                {"detail": "student_ids (non-empty list) is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        items = []
        for sid in student_ids:
            student = CustomUser.objects.filter(id=sid).first()
            if student is None:
                return Response(
                    {"detail": f"Student {sid} not found."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if not _can_access_student_record(request.user, student):
                return Response(
                    {
                        "detail": "You do not have a legitimate educational "
                        f"interest in student {sid}'s records."
                    },
                    status=status.HTTP_403_FORBIDDEN,
                )
            items.append(
                {
                    "student_id": sid,
                    "document": ers.build_education_record(student),
                }
            )

        job = create_job(
            kind="education_record",
            requested_by_id=request.user.id,
            params={"student_ids": student_ids},
        )
        render_pdf_batch.delay(job["job_id"], "education_record", items)
        _audit(
            actor=request.user,
            action=AuditEventAction.EDUCATION_RECORD_EXPORTED,
            target_id="batch",
            target_type="education_record_batch",
            metadata={
                "scope": "batch",
                "students": len(student_ids),
                "job_id": job["job_id"],
            },
        )
        return Response(
            {"job_id": job["job_id"], "status": "pending"},
            status=status.HTTP_202_ACCEPTED,
        )

    @require_perm(Permission.GRADEBOOK_VIEW)
    def get(self, request):
        """Poll a job: GET ...?job_id=... → status/download_url."""
        from academic.services.pdf_batch_service import get_job

        job_id = request.query_params.get("job_id") or ""
        job = get_job(job_id)
        if job is None:
            return Response(
                {"detail": "Unknown or expired job."},
                status=status.HTTP_404_NOT_FOUND,
            )
        if job["requested_by"] != request.user.id:
            return Response(
                {"detail": "This job belongs to another user."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return Response(job)
