"""
Activity analytics API (P2 item 9).

    GET  /api/offerings/<id>/analytics/students/
        Per-student Course Activity table (last access, missed dues,
        messages, discussion posts, grade, alerts).
    GET  /api/assessments/<id>/student-activity/
        Student Activity Details for one assessment (attempt access
        times, time spent, attempts per student).
    GET  /api/offerings/<id>/analytics/retention/
        Evaluate at-risk rules; return thresholds + open alerts.
    PUT  /api/offerings/<id>/analytics/retention/
        Update the offering's retention thresholds, then re-evaluate.
    POST /api/offerings/<id>/analytics/retention/alerts/<alert_id>/
        {"action": "acknowledge" | "dismiss" | "reopen"}
    GET  /api/offerings/<id>/analytics/reports/
        Named course-reports catalogue.
    GET  /api/offerings/<id>/analytics/reports/<slug>/
        Run a report: ?format=json|csv|pdf&date_from=&date_to=&student_id=

**Instructor-only, enforced here.** Every endpoint requires staff
standing in the offering's course (``course_access(...).is_staff`` —
the same admission as the Analytics tab). A learner calling any of
these directly gets 403: students never see other students' activity,
and there is deliberately no self-service variant of these payloads.
Bulk reads/exports draw the FERPA budgets and are audited, matching
``CourseAnalyticsView``.
"""
from __future__ import annotations

import logging
from datetime import datetime, time

from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from academic.models import CourseOffering
from academic.services.course_access import course_access, course_id_for_offering
from academic.services.course_reports_service import (
    REPORTS,
    build_report,
    report_csv,
    report_pdf,
)
from academic.services.student_activity_service import (
    assessment_student_activity,
    evaluate_retention,
    serialize_alert,
    student_activity_rows,
    thresholds_for,
)
from core_platform.api import LenientFormatContentNegotiation
from core_platform.audit import AuditEventAction
from core_platform.ferpa_guard import guard_record_bulk_access, guard_record_bulk_export
from core_platform.rbac import Permission, require_perm

from .education_record_views import _audit

logger = logging.getLogger(__name__)


def _staff_offering(request, offering_id):
    """(offering, None) for course staff, else (None, error Response)."""
    offering = get_object_or_404(
        CourseOffering.objects.select_related("course", "term"), pk=offering_id,
    )
    course_id = course_id_for_offering(offering.id)
    access = course_access(request.user, course_id) if course_id else None
    if access is None or not access.is_member:
        return None, Response(
            {"detail": "You do not have access to this course."},
            status=status.HTTP_403_FORBIDDEN,
        )
    if not access.is_staff:
        return None, Response(
            {"detail": "Only course staff can view student activity."},
            status=status.HTTP_403_FORBIDDEN,
        )
    return offering, None


def _audit_bulk(request, offering, record_type, frequency, **extra):
    _audit(
        actor=request.user,
        action=AuditEventAction.USER_RECORD_ACCESSED,
        target_type="course_offering",
        target_id=offering.id,
        metadata={
            "record_type": record_type,
            "scope": "offering",
            "offering_id": offering.id,
            "access_frequency": frequency,
            **extra,
        },
    )


def _parse_date(value, *, end_of_day=False):
    """ISO date/datetime query param → aware datetime, or None. Raises ValueError."""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError(f"Invalid date: {value!r} (expected YYYY-MM-DD).")
    if parsed.tzinfo is None:
        if end_of_day and "T" not in value:
            parsed = datetime.combine(parsed.date(), time.max)
        parsed = timezone.make_aware(parsed)
    return parsed


class StudentActivityView(APIView):
    """Per-student Course Activity table for one offering."""

    permission_classes = [IsAuthenticated]

    @require_perm(Permission.COURSE_VIEW)
    def get(self, request, offering_id):
        offering, error = _staff_offering(request, offering_id)
        if error:
            return error
        frequency = guard_record_bulk_access(request.user, request)
        thresholds = thresholds_for(offering)
        rows = student_activity_rows(offering, thresholds=thresholds)
        _audit_bulk(request, offering, "student_activity", frequency)
        return Response({
            "offering_id": offering.id,
            "generated_at": timezone.now().isoformat(),
            "thresholds": thresholds,
            "students": rows,
            "at_risk_count": sum(1 for r in rows if r["at_risk"]),
        })


class AssessmentStudentActivityView(APIView):
    """Student Activity Details for one assessment (results area)."""

    permission_classes = [IsAuthenticated]

    @require_perm(Permission.COURSE_VIEW)
    def get(self, request, assessment_id):
        from assessment.models import Assessment

        assessment = get_object_or_404(
            Assessment.objects.select_related("course_offering"), pk=assessment_id,
        )
        offering, error = _staff_offering(request, assessment.course_offering_id)
        if error:
            return error
        frequency = guard_record_bulk_access(request.user, request)
        payload = assessment_student_activity(assessment)
        _audit_bulk(request, offering, "assessment_student_activity", frequency,
                    assessment_id=assessment.id)
        return Response(payload)


class RetentionView(APIView):
    """Retention Center: evaluate rules (GET) / set thresholds (PUT)."""

    permission_classes = [IsAuthenticated]

    @require_perm(Permission.COURSE_VIEW)
    def get(self, request, offering_id):
        offering, error = _staff_offering(request, offering_id)
        if error:
            return error
        frequency = guard_record_bulk_access(request.user, request)
        payload = evaluate_retention(offering)
        _audit_bulk(request, offering, "retention_alerts", frequency)
        return Response(payload)

    @require_perm(Permission.COURSE_VIEW)
    def put(self, request, offering_id):
        offering, error = _staff_offering(request, offering_id)
        if error:
            return error
        from academic.models.activity_tracking import RetentionSettings

        data = request.data or {}
        try:
            inactivity_days = int(data.get("inactivity_days", 7))
            missed_threshold = int(data.get("missed_threshold", 1))
            grade_below = float(data.get("grade_below_percent", 70))
        except (TypeError, ValueError):
            return Response(
                {"detail": "Thresholds must be numeric."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if inactivity_days < 0 or missed_threshold < 1 or not 0 <= grade_below <= 100:
            return Response(
                {"detail": "inactivity_days ≥ 0, missed_threshold ≥ 1, "
                           "grade_below_percent within 0–100."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        RetentionSettings.objects.update_or_create(
            offering=offering,
            defaults={
                "enabled": bool(data.get("enabled", True)),
                "inactivity_days": inactivity_days,
                "missed_threshold": missed_threshold,
                "grade_below_percent": grade_below,
                "updated_by": request.user,
            },
        )
        return Response(evaluate_retention(offering))


class RetentionAlertActionView(APIView):
    """Acknowledge / dismiss / reopen one retention alert."""

    permission_classes = [IsAuthenticated]

    @require_perm(Permission.COURSE_VIEW)
    def post(self, request, offering_id, alert_id):
        offering, error = _staff_offering(request, offering_id)
        if error:
            return error
        from academic.models.activity_tracking import RetentionAlert

        alert = get_object_or_404(
            RetentionAlert.objects.select_related("student"),
            pk=alert_id, offering=offering,
        )
        action = (request.data or {}).get("action")
        now = timezone.now()
        if action == "acknowledge":
            alert.status = RetentionAlert.Status.ACKNOWLEDGED
            alert.acknowledged_by = request.user
            alert.acknowledged_at = now
        elif action == "dismiss":
            alert.status = RetentionAlert.Status.DISMISSED
            alert.dismissed_by = request.user
            alert.dismissed_at = now
        elif action == "reopen":
            alert.status = RetentionAlert.Status.ACTIVE
            alert.acknowledged_by = alert.acknowledged_at = None
            alert.dismissed_by = alert.dismissed_at = None
        else:
            return Response(
                {"detail": "action must be acknowledge|dismiss|reopen."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        alert.save()
        return Response(serialize_alert(alert))


class CourseReportsCatalogueView(APIView):
    """The named reports an instructor can run for this offering."""

    permission_classes = [IsAuthenticated]

    @require_perm(Permission.COURSE_VIEW)
    def get(self, request, offering_id):
        offering, error = _staff_offering(request, offering_id)
        if error:
            return error
        return Response({"offering_id": offering.id, "reports": REPORTS})


class CourseReportRunView(APIView):
    """Run one catalogue report as JSON preview, CSV or PDF download."""

    permission_classes = [IsAuthenticated]
    # ?format=csv|pdf are served as plain HttpResponses; DRF's default
    # negotiation would 404 them before the view runs (same fix as the
    # attendance report views).
    content_negotiation_class = LenientFormatContentNegotiation

    @require_perm(Permission.COURSE_VIEW)
    def get(self, request, offering_id, slug):
        offering, error = _staff_offering(request, offering_id)
        if error:
            return error
        report_format = request.query_params.get("format", "json").lower()
        if report_format not in {"json", "csv", "pdf"}:
            return Response(
                {"detail": "format must be json|csv|pdf."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            date_from = _parse_date(request.query_params.get("date_from"))
            date_to = _parse_date(request.query_params.get("date_to"), end_of_day=True)
            student_raw = request.query_params.get("student_id")
            student_id = int(student_raw) if student_raw else None
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        from academic.services.course_reports_service import REPORT_BY_SLUG

        if slug not in REPORT_BY_SLUG:
            return Response(
                {"detail": f"Unknown report: {slug}."},
                status=status.HTTP_404_NOT_FOUND,
            )
        try:
            report = build_report(
                slug, offering,
                date_from=date_from, date_to=date_to, student_id=student_id,
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        if report_format == "json":
            frequency = guard_record_bulk_access(request.user, request)
            _audit_bulk(request, offering, "course_report", frequency,
                        report=slug, format="json")
            return Response(report)

        frequency = guard_record_bulk_export(
            request.user, students_count=report["row_count"], request=request,
        )
        _audit_bulk(request, offering, "course_report", frequency,
                    report=slug, format=report_format)
        filename = f"{slug}-offering-{offering.id}.{report_format}"
        if report_format == "csv":
            response = HttpResponse(report_csv(report), content_type="text/csv")
        else:
            response = HttpResponse(report_pdf(report), content_type="application/pdf")
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        return response
