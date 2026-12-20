"""
Per-course attendance print/export endpoints — §5.1 scope matrix
(docs/lms-upgrade/Unified_System_Upgrade.md, PART V "Transcript &
Attendance Printing/Export" + §5.2 API exposure).

Implements the matrix row "Per-Course Attendance" (Student, Instructor,
Administrator → PDF, JSON, CSV → session dates, attendance status,
hours attended, absence reasons) and the §5.2 routes:

  GET /api/courses/{offering_id}/attendance/print/?format=json|pdf|csv
      One offering's whole roster. Course staff or tenant admin only
      (a roster spans every enrollee, so a student cannot read it).
  GET /api/students/{student_id}/attendance/?format=json|pdf|csv
      One student's attendance across their enrollments. The subject
      themselves, or a school official with legitimate educational
      interest.
  GET /api/students/{student_id}/attendance/summary/
      The same scoping, but a lightweight per-course roll-up for
      dashboards — never a document, so no export budget is drawn.

Format decides which FERPA budget is drawn, matching the existing
split (transcript view = read, CSV/PDF download = export):

  * ``json`` — inline read   → bulk/per-student **read** guard,
    audited ``user.record_accessed``.
  * ``pdf`` / ``csv`` — a downloadable document → **export** guard,
    audited ``education_record.exported``.

A roster document has no single subject to attribute to, so it draws
the actor-only bulk budget; a per-student document draws both the
actor's and that student's budgets. Because read and export counters
are separate buckets, an official alternating between inline views and
downloads still trips the burst in either budget — but the shared
``actor_read`` bucket means they cannot dilute the read side by
rotating endpoints (see ferpa_guard).

Authorization helpers are imported from the modules that already own
them (``attendance_views._is_staff_for``,
``education_record_views._can_access_student_record``) rather than
re-implemented here — two copies of a FERPA scope check is how one
of them ends up wrong.
"""
from __future__ import annotations

import logging

from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models.custom_user import CustomUser
from academic.models import CourseOffering, Enrollment
from academic.services import attendance_report_service as ars
from academic.services import attendance_service
from academic.services.attendance_report_pdf import render_attendance_pdf
from academic.services.attendance_service import attendance_summary
from core_platform.api import (
    LenientFormatContentNegotiation,
    check_rate_limit,
    too_many_requests,
)
from core_platform.audit import AuditEventAction
from core_platform.ferpa_guard import (
    guard_record_access,
    guard_record_bulk_access,
    guard_record_bulk_export,
    guard_record_export,
)
from core_platform.rbac import Permission, require_perm

from .attendance_views import _is_staff_for
from .education_record_views import (
    _can_access_student_record,
    _audit,
)

logger = logging.getLogger(__name__)

#: JSON is an inline read; pdf/csv are downloadable documents.
READ_FORMATS = ("json",)
EXPORT_FORMATS = ("pdf", "csv")
ATTENDANCE_FORMATS = READ_FORMATS + EXPORT_FORMATS


def _rate_limited(request, limit_key: str):
    """429 when the caller exhausts the attendance bucket, else None.

    Checked before any document is assembled — rendering is the
    expensive part, and the limiter must gate the work, not just
    the response. Own copy (not imported from education_record_views)
    so the message names the right bucket and tests can patch this
    module's ``check_rate_limit`` without reaching into a sibling.
    """
    allowed, retry_after = check_rate_limit(request, limit_key)
    if not allowed:
        return too_many_requests(
            retry_after=retry_after,
            detail=(
                "Attendance report rate limit exceeded for "
                f"'{limit_key}'. Retry after {retry_after}s."
            ),
        )
    return None


def _requested_format(request, default: str = "json") -> str | None:
    """Negotiate ?format= against the attendance renderer set.

    Returns the format, or None when unsupported — the caller answers
    400 naming what is available (DRF's negotiation would 404 instead,
    hiding which formats are valid).
    """
    fmt = (request.query_params.get("format") or default).strip().lower()
    return fmt if fmt in ATTENDANCE_FORMATS else None


def _wants_detail(request) -> bool:
    """?detail=1 asks for the flattened session matrix instead of
    the per-student summary sheet (where absence reasons live)."""
    value = (request.query_params.get("detail") or "").strip().lower()
    return value in ("1", "true", "yes", "on")


def _csv_response(document, base_name: str, *, detail: bool) -> HttpResponse:
    """Render the report as a CSV attachment."""
    body = ars.attendance_csv(document, detail=detail)
    suffix = "-sessions" if detail else ""
    response = HttpResponse(body, content_type="text/csv")
    response["Content-Disposition"] = (
        f'attachment; filename="{base_name}{suffix}.csv"'
    )
    return response


def _pdf_response(document, base_name: str, label: str):
    """Render the attendance document as a PDF attachment.

    Rendering happens after the FERPA guard and audit logging in the
    view, so a failed render never bypasses access controls — and a
    successful one is still logged.
    """
    try:
        pdf_bytes = render_attendance_pdf(document)
    except Exception:
        logger.exception("attendance %s PDF rendering failed", label)
        return Response(
            {"detail": "Attendance PDF generation failed."},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )
    response = HttpResponse(pdf_bytes, content_type="application/pdf")
    response["Content-Disposition"] = (
        f'attachment; filename="{base_name}.pdf"'
    )
    return response


class AttendanceOfferingReportView(APIView):
    """GET /api/courses/{offering_id}/attendance/print/ — the §5.1 row."""

    content_negotiation_class = LenientFormatContentNegotiation

    @require_perm(Permission.GRADEBOOK_VIEW)
    def get(self, request, offering_id, *args, **kwargs):
        record_format = _requested_format(request)
        if record_format is None:
            return Response(
                {"detail": f"Unsupported format. Use "
                           f"?format={{{'|'.join(ATTENDANCE_FORMATS)}}}."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        limited = _rate_limited(request, "attendance_report")
        if limited:
            return limited

        offering = get_object_or_404(CourseOffering, pk=offering_id)
        if not _is_staff_for(request.user, offering):
            return Response(
                {"detail": "Only course staff can export this course's "
                           "attendance roster."},
                status=status.HTTP_403_FORBIDDEN,
            )

        document = ars.build_attendance_report(offering=offering)
        students_in_document = document["report"]["students"]

        if record_format in READ_FORMATS:
            frequency = guard_record_bulk_access(request.user, request)
            _audit(
                actor=request.user,
                action=AuditEventAction.USER_RECORD_ACCESSED,
                target_id=offering.id,
                target_type="course_offering",
                metadata={
                    "record_type": "attendance",
                    "scope": "offering",
                    "format": record_format,
                    "offering_id": offering.id,
                    "course_code": offering.course.code,
                    "students_in_document": students_in_document,
                    "access_frequency": frequency,
                },
            )
            return Response(document)

        burst = guard_record_bulk_export(
            request.user,
            students_count=students_in_document,
            request=request,
        )
        _audit(
            actor=request.user,
            action=AuditEventAction.EDUCATION_RECORD_EXPORTED,
            target_id=offering.id,
            target_type="course_offering",
            metadata={
                "record_type": "attendance",
                "scope": "offering",
                "format": record_format,
                "offering_id": offering.id,
                "course_code": offering.course.code,
                "students_in_document": students_in_document,
                "sessions": document["report"]["sessions"],
                "export_frequency": burst,
            },
        )
        base_name = f"attendance-{offering.course.code}-{offering.id}"
        if record_format == "csv":
            return _csv_response(
                document, base_name, detail=_wants_detail(request))
        return _pdf_response(document, base_name, "roster")


class AttendanceStudentReportView(APIView):
    """GET /api/students/{student_id}/attendance/ — one student's record."""

    content_negotiation_class = LenientFormatContentNegotiation

    @require_perm(Permission.GRADEBOOK_VIEW)
    def get(self, request, student_id, *args, **kwargs):
        record_format = _requested_format(request)
        if record_format is None:
            return Response(
                {"detail": f"Unsupported format. Use "
                           f"?format={{{'|'.join(ATTENDANCE_FORMATS)}}}."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        limited = _rate_limited(request, "attendance_report")
        if limited:
            return limited

        student = get_object_or_404(CustomUser, id=student_id)
        if not _can_access_student_record(request.user, student):
            return Response(
                {"detail": "You do not have a legitimate educational "
                           "interest in this student's records."},
                status=status.HTTP_403_FORBIDDEN,
            )

        document = ars.build_attendance_report(student=student)
        scope = "self" if request.user.id == student.id else "staff"
        base_name = f"attendance-{student.id}"

        if record_format in READ_FORMATS:
            frequency = guard_record_access(
                request.user, student, request)
            _audit(
                actor=request.user,
                action=AuditEventAction.USER_RECORD_ACCESSED,
                target_id=student.id,
                metadata={
                    "record_type": "attendance",
                    "scope": scope,
                    "format": record_format,
                    "student_id": str(student.id),
                    "courses": len(document["students"]),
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
                "record_type": "attendance",
                "scope": scope,
                "format": record_format,
                "student_id": str(student.id),
                "courses": len(document["students"]),
                "export_frequency": burst,
            },
        )
        if record_format == "csv":
            return _csv_response(
                document, base_name, detail=_wants_detail(request))
        return _pdf_response(document, base_name, "student")


class AttendanceStudentSummaryView(APIView):
    """GET /api/students/{student_id}/attendance/summary/ — roll-up only.

    Inline JSON, never a document, so it draws the read budget only.
    Powers the dashboard without an export event on the audit trail.
    """

    content_negotiation_class = LenientFormatContentNegotiation

    @require_perm(Permission.GRADEBOOK_VIEW)
    def get(self, request, student_id, *args, **kwargs):
        limited = _rate_limited(request, "attendance_report")
        if limited:
            return limited

        student = get_object_or_404(CustomUser, id=student_id)
        if not _can_access_student_record(request.user, student):
            return Response(
                {"detail": "You do not have a legitimate educational "
                           "interest in this student's records."},
                status=status.HTTP_403_FORBIDDEN,
            )

        frequency = guard_record_access(request.user, student, request)
        enrollments = (
            Enrollment.objects
            .filter(student=student)
            .select_related(
                "course_offering", "course_offering__course",
                "course_offering__term",
            )
            .order_by("course_offering__course__code")
        )
        courses = []
        for enrollment in enrollments:
            offering = enrollment.course_offering
            summary = attendance_summary(enrollment)
            courses.append({
                "course_code": offering.course.code,
                "course_title": offering.course.title,
                "section": offering.section,
                "term": offering.term.name,
                "enrollment_status": enrollment.status,
                **summary,
            })

        _audit(
            actor=request.user,
            action=AuditEventAction.USER_RECORD_ACCESSED,
            target_id=student.id,
            metadata={
                "record_type": "attendance_summary",
                "scope": ("self" if request.user.id == student.id
                          else "staff"),
                "format": "json",
                "courses": len(courses),
                "access_frequency": frequency,
            },
        )
        return Response({
            "student_id": student.id,
            "student_name": student.get_full_name(),
            "courses": courses,
        })


class RegulatoryAttendanceReportView(APIView):
    """GET /api/courses/{offering_id}/attendance/regulatory/

    Mapping §15.3 row #19 — the attendance return an aviation authority
    reads: per candidate, sessions attended and the flight / simulator /
    ground hours those sessions credited, together with an explicit
    count of unattributed sessions.

    ``?format=csv`` emits the same rows as an attachment. Both draw the
    export guard when a document leaves the system, matching the rest of
    this module: it is training-record data about named people.
    """

    content_negotiation_class = LenientFormatContentNegotiation

    @require_perm(Permission.GRADEBOOK_VIEW)
    def get(self, request, offering_id, *args, **kwargs):
        record_format = _requested_format(request)
        if record_format is None:
            return Response(
                {"detail": f"Unsupported format. Use "
                           f"?format={{{'|'.join(ATTENDANCE_FORMATS)}}}."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        limited = _rate_limited(request, "attendance_report")
        if limited:
            return limited

        offering = get_object_or_404(CourseOffering, pk=offering_id)
        if not _is_staff_for(request.user, offering):
            return Response(
                {"detail": "Only course staff can export this course's "
                           "regulatory attendance return."},
                status=status.HTTP_403_FORBIDDEN,
            )

        document = attendance_service.regulatory_attendance_report(
            offering=offering)
        students_in_document = document["totals"]["students"]

        if record_format in READ_FORMATS:
            frequency = guard_record_bulk_access(request.user, request)
            _audit(
                actor=request.user,
                action=AuditEventAction.USER_RECORD_ACCESSED,
                target_id=offering.id,
                target_type="course_offering",
                metadata={
                    "record_type": "regulatory_attendance",
                    "scope": "offering",
                    "format": record_format,
                    "offering_id": offering.id,
                    "course_code": offering.course.code,
                    "students_in_document": students_in_document,
                    "access_frequency": frequency,
                },
            )
            return Response(document)

        burst = guard_record_bulk_export(
            request.user, students_count=students_in_document,
            request=request,
        )
        _audit(
            actor=request.user,
            action=AuditEventAction.EDUCATION_RECORD_EXPORTED,
            target_id=offering.id,
            target_type="course_offering",
            metadata={
                "record_type": "regulatory_attendance",
                "scope": "offering",
                "format": record_format,
                "offering_id": offering.id,
                "course_code": offering.course.code,
                "students_in_document": students_in_document,
                "export_frequency": burst,
            },
        )
        base_name = f"regulatory-attendance-{offering.course.code}-{offering.id}"
        if record_format == "csv":
            body = attendance_service.regulatory_attendance_csv(document)
            response = HttpResponse(body, content_type="text/csv")
            response["Content-Disposition"] = (
                f'attachment; filename="{base_name}.csv"'
            )
            return response
        try:
            pdf_bytes = render_attendance_pdf(document)
        except Exception:
            logger.exception("regulatory attendance PDF rendering failed")
            return Response(
                {"detail": "Attendance PDF generation failed."},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )
        response = HttpResponse(pdf_bytes, content_type="application/pdf")
        response["Content-Disposition"] = (
            f'attachment; filename="{base_name}.pdf"'
        )
        return response



