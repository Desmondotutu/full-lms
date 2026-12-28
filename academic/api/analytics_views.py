"""
Course analytics API — the Analytics tab of the course view
(INSTRUCTOR-COURSE-VIEW-SPEC §1.3, instructor-only).

    GET /api/offerings/<offering_id>/analytics/

One request, one screenful: roster, attendance, grades, content completion and
weekly activity for one offering, all computed by
``academic.services.course_analytics_service``.

**Instructor-only, and enforced here rather than by hiding the tab.** The
spec's rule is that analytics is staff-only; a client that renders the tab
conditionally is a UI convention, not an authorization boundary, so the check
is ``course_access(...).is_staff`` — the same per-course admission the
attendance panel uses — and a learner who calls the endpoint directly gets a
403 rather than somebody else's class statistics.

**Aggregates only, but still a record read.** The payload names no student, so
it is not the "who is failing" view (that is the progress report, which audits
per-student access). It is still a read across the cohort, so it draws the
FERPA bulk-read budget and is audited like the progress report.
"""
from __future__ import annotations

import logging

from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from academic.models import CourseOffering, Institution
from academic.services.course_access import course_access, course_id_for_offering
from academic.services.course_analytics_service import (
    institution_rollup,
    offering_analytics,
    offering_scatter,
    offering_submission_summary,
)
from core_platform.audit import AuditEventAction
from core_platform.ferpa_guard import guard_record_bulk_access
from core_platform.rbac import Permission, has_permission, require_perm

from .education_record_views import _audit

logger = logging.getLogger(__name__)


class CourseAnalyticsView(APIView):
    """``GET /api/offerings/<offering_id>/analytics/`` — one course's numbers."""

    permission_classes = [IsAuthenticated]

    @require_perm(Permission.COURSE_VIEW)
    def get(self, request, offering_id, *args, **kwargs):
        offering = get_object_or_404(
            CourseOffering.objects.select_related("course", "term"), pk=offering_id,
        )

        course_id = course_id_for_offering(offering.id)
        access = course_access(request.user, course_id) if course_id else None
        if access is None or not access.is_member:
            return Response(
                {"detail": "You do not have access to this course."},
                status=status.HTTP_403_FORBIDDEN,
            )
        if not access.is_staff:
            # Instructor-only per the spec: a learner is not a denial of
            # membership, it is a denial of this capability.
            return Response(
                {"detail": "Only course staff can view course analytics."},
                status=status.HTTP_403_FORBIDDEN,
            )

        # The payload spans every enrolled student, so it draws the bulk-read
        # budget exactly as the progress report does.
        frequency = guard_record_bulk_access(request.user, request)
        payload = offering_analytics(offering)
        _audit(
            actor=request.user,
            action=AuditEventAction.USER_RECORD_ACCESSED,
            target_type="user",
            target_id=request.user.id,
            metadata={
                "record_type": "course_analytics",
                "scope": "offering",
                "offering_id": offering.id,
                "access_frequency": frequency,
            },
        )
        return Response(payload)


#: The institution roll-up is gated on ``tenant.view_analytics``
#: (28 Dec 2026 ruling): institution_admin, platform_admin,
#: accountable_manager, head_of_training and quality_manager hold it
#: by default, and an admin may grant it explicitly via a CustomRole.
#: Course-scoped scatter/submissions keep their course-staff check.


class AdvancedAnalyticsView(APIView):
    """Advanced analytics (T-AN-01), routed at ``GET /api/analytics/``.

    - ?kind=scatter&offering_id=      grade vs completion scatter (course staff)
    - ?kind=submissions&offering_id=  per-assessment submission summary (course staff)
    - ?kind=rollup[&institution_id=]  institution roll-up (tenant.view_analytics;
      institution_id optional when exactly one institution exists)

    This view + ``frontend/src/api/advancedAnalytics.ts`` were dead code
    (unrouted/unimported) until P2 item 9. Kept rather than removed:
    the underlying service functions are tested
    (``tests/api/test_advanced_analytics.py``), the scatter/submission
    payloads are not duplicated by the aggregates tab, and the roll-up
    is the only institution-level view (G9). Scatter names students, so
    it draws the FERPA bulk-read budget and is audited like the
    per-student activity table.
    """

    permission_classes = [IsAuthenticated]

    def _staff_offering(self, request, offering_id):
        offering = get_object_or_404(CourseOffering, pk=offering_id)
        course_id = course_id_for_offering(offering.id)
        access = course_access(request.user, course_id) if course_id else None
        if access is None or not access.is_staff:
            return None
        return offering

    @require_perm(Permission.COURSE_VIEW)
    def get(self, request):
        kind = request.query_params.get("kind")
        if kind == "scatter":
            offering_id = request.query_params.get("offering_id")
            if not offering_id:
                return Response({"detail": "offering_id required."},
                                status=status.HTTP_400_BAD_REQUEST)
            offering = self._staff_offering(request, offering_id)
            if offering is None:
                return Response({"detail": "Staff access required."},
                                status=status.HTTP_403_FORBIDDEN)
            frequency = guard_record_bulk_access(request.user, request)
            _audit(
                actor=request.user,
                action=AuditEventAction.USER_RECORD_ACCESSED,
                target_type="course_offering",
                target_id=offering.id,
                metadata={
                    "record_type": "advanced_analytics_scatter",
                    "scope": "offering",
                    "offering_id": offering.id,
                    "access_frequency": frequency,
                },
            )
            return Response(offering_scatter(offering))
        if kind == "submissions":
            offering_id = request.query_params.get("offering_id")
            if not offering_id:
                return Response({"detail": "offering_id required."},
                                status=status.HTTP_400_BAD_REQUEST)
            offering = self._staff_offering(request, offering_id)
            if offering is None:
                return Response({"detail": "Staff access required."},
                                status=status.HTTP_403_FORBIDDEN)
            return Response(offering_submission_summary(offering))
        if kind == "rollup":
            if not has_permission(
                request.user, Permission.TENANT_VIEW_ANALYTICS
            ):
                return Response(
                    {"detail": "Institution analytics access required."},
                    status=status.HTTP_403_FORBIDDEN)
            institution_id = request.query_params.get("institution_id")
            if institution_id:
                institution = get_object_or_404(Institution, pk=institution_id)
            else:
                institutions = list(Institution.objects.all()[:2])
                if len(institutions) != 1:
                    return Response(
                        {"detail": "institution_id required."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                institution = institutions[0]
            return Response(institution_rollup(institution))
        return Response({"detail": "kind must be scatter|submissions|rollup."},
                        status=status.HTTP_400_BAD_REQUEST)
