"""
Phase E API surface:

- GET  /api/calendar-feed.ics?token=…     token-authenticated ICS feed
- GET  /api/activity-stream/              Ultra-style activity feed
- GET/POST /api/calendar-feed-token/      manage the user's feed token
- GET  /api/receipts/{id}/pdf/            submission receipt PDF
- POST /api/originality/{attempt_id}/     run an originality check
"""
import logging

from django.core.exceptions import ValidationError
from django.http import HttpResponse
from rest_framework import serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from core_platform.audit import AuditLogger
from core_platform.rbac import Permission, require_perm
from academic.models import (
    CalendarEvent,
    CalendarFeedToken,
    Enrollment,
    OriginalityReport,
    SCORMPackage,
)
from academic.services import activity_stream_service, ics_service
from academic.services.originality_service import check_attempt

logger = logging.getLogger(__name__)


class CalendarFeedTokenView(APIView):
    """GET returns (creating if needed) the user's feed token + URL."""

    def get(self, request):
        token_obj, _ = CalendarFeedToken.objects.get_or_create(user=request.user)
        return Response({
            "token": token_obj.token,
            "url": ics_service.feed_url(request, token_obj.token),
            "include_course_events": token_obj.include_course_events,
            "include_deadlines": token_obj.include_deadlines,
        })

    def post(self, request):
        """POST rotates the token (e.g. after a leak)."""
        token_obj, _ = CalendarFeedToken.objects.get_or_create(user=request.user)
        token_obj.token = ics_service.generate_token()
        token_obj.save(update_fields=["token"])
        _audit(request.user, "calendarfeed.rotated", token_obj, {})
        return Response({
            "token": token_obj.token,
            "url": ics_service.feed_url(request, token_obj.token),
        })


class CalendarFeedICS(APIView):
    """
    Public, token-authenticated ICS feed for external calendar clients.
    No session required — the token IS the credential (rows #6–7).
    """

    authentication_classes: list = []
    permission_classes: list = []

    def get(self, request):
        token_value = request.query_params.get("token", "")
        token_obj = CalendarFeedToken.objects.filter(token=token_value).first()
        if token_obj is None:
            return HttpResponse("Invalid token.", status=404)

        user = token_obj.user
        enrolled_offering_ids = list(
            Enrollment.objects.filter(
                student=user, status="active",
            ).values_list("course_offering_id", flat=True)
        )
        taught_ids = list(user.courses_taught.values_list("id", flat=True))

        events = CalendarEvent.objects.filter(
            tenant_wide=True,
        ) | CalendarEvent.objects.filter(
            course_offering_id__in=enrolled_offering_ids + taught_ids,
        )
        events = events.order_by("start_datetime")[:500]

        ics = ics_service.build_ics(
            [e.to_ical_dict() for e in events],
            calendar_name=f"AviatoLMS — {user.get_full_name() or user.email}",
        )
        token_obj.touch()
        response = HttpResponse(ics, content_type="text/calendar; charset=utf-8")
        response["Content-Disposition"] = (
            'attachment; filename="aviatolms-calendar.ics"'
        )
        return response


class ActivityStreamView(APIView):
    """GET /api/activity-stream/ — the user's cross-course feed (row #1)."""

    def get(self, request):
        limit = min(int(request.query_params.get("limit", 30) or 30), 100)
        return Response(activity_stream_service.activity_stream(
            request.user, limit=limit,
        ))


class ReceiptPdfView(APIView):
    """GET /api/receipts/{id}/pdf/ — printable proof of submission (#65)."""

    def get(self, request, receipt_id):
        from assessment.models import SubmissionReceipt
        from assessment.services.receipt_service import generate_receipt_pdf

        receipt = SubmissionReceipt.objects.select_related(
            "attempt__assessment__course_offering__course", "attempt__student",
        ).filter(pk=receipt_id).first()
        if receipt is None:
            return Response({"detail": "Not found."}, status=404)
        # owner or assessment staff only
        is_owner = receipt.attempt.student_id == request.user.id
        is_staff = (
            request.user.role == "institution_admin"
            or receipt.attempt.assessment.course_offering.instructor_id
            == request.user.id
        )
        if not (is_owner or is_staff):
            return Response(
                {"detail": "Not allowed."}, status=status.HTTP_403_FORBIDDEN,
            )
        try:
            pdf = generate_receipt_pdf(receipt)
        except Exception:
            logger.exception("receipt pdf failed")
            return Response(
                {"detail": "PDF generation failed."},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )
        response = HttpResponse(pdf, content_type="application/pdf")
        response["Content-Disposition"] = (
            f'attachment; filename="receipt_{receipt.receipt_id[:12]}.pdf"'
        )
        return response


class SCORMPackageSerializer(serializers.ModelSerializer):
    course_code = serializers.CharField(source="course.code", read_only=True)
    package_file = serializers.FileField(write_only=True, required=False, allow_null=True)

    class Meta:
        model = SCORMPackage
        fields = [
            "id", "course", "course_code", "title", "version",
            "manifest_identifier", "launch_file", "package_file", "uploaded_by",
            "created_at", "updated_at",
        ]
        read_only_fields = ["id", "uploaded_by", "created_at", "updated_at"]


class SCORMPackageViewSet(viewsets.ModelViewSet):
    """
    SCORM package import/management (row #18). Import accepts manifest
    metadata; a full zip-parse pipeline can enrich it later.
    """

    serializer_class = SCORMPackageSerializer

    def get_queryset(self):
        user = self.request.user
        qs = SCORMPackage.objects.select_related("course")
        course_id = self.request.query_params.get("course")
        if course_id:
            qs = qs.filter(course_id=course_id)
        if user.role != "institution_admin":
            from academic.models import CourseOffering
            from academic.models.teaching import TeachingAssignment
            # courses_taught yields OFFERING ids — map to course ids
            courses = set(
                user.courses_taught.values_list("course_id", flat=True)
            ) | set(
                TeachingAssignment.objects.filter(user=user).values_list(
                    "offering__course_id", flat=True,
                )
            )
            qs = qs.filter(course_id__in=courses)
        return qs

    @require_perm(Permission.COURSE_EDIT)
    def create(self, request, *args, **kwargs):
        return super().create(request, *args, **kwargs)

    @require_perm(Permission.COURSE_VIEW)
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @require_perm(Permission.COURSE_VIEW)
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)

    @require_perm(Permission.COURSE_EDIT)
    def destroy(self, request, *args, **kwargs):
        return super().destroy(request, *args, **kwargs)

    def perform_create(self, serializer):
        from academic.services import scorm_service

        package_file = serializer.validated_data.pop("package_file", None)
        package = serializer.save(uploaded_by=self.request.user)
        if package_file is not None:
            try:
                scorm_service.import_package_zip(package, package_file)
            except ValidationError as exc:
                package.delete()
                raise serializers.ValidationError(
                    {"package_file": exc.messages}
                )
        _audit(self.request.user, "scorm.imported", package,
               {"course_id": package.course_id,
                "launch_file": package.launch_file})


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
            return Response(
                {"detail": exc.messages}, status=status.HTTP_400_BAD_REQUEST,
            )
        _audit(request.user, "originality.checked", attempt,
               {"provider": provider, "score": str(report.similarity_score)})
        return Response({
            "id": report.id,
            "provider": report.provider,
            "status": report.status,
            "similarity_score": report.similarity_score,
            "matches": report.matches,
        })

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
        return Response([{
            "id": r.id,
            "attempt": r.attempt_id,
            "provider": r.provider,
            "status": r.status,
            "similarity_score": r.similarity_score,
            "report_url": r.report_url,
        } for r in qs[:100]])


def _audit(actor, action, target, metadata):
    try:
        AuditLogger().log(
            actor=actor,
            action=action,
            target_type=target.__class__.__name__.lower(),
            target_id=target.id,
            metadata=metadata or {},
        )
    except Exception:
        logger.debug("audit failed for %s", action, exc_info=True)
