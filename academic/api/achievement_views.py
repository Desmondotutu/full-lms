"""
Achievements API — the Achievements tab of the course view
(INSTRUCTOR-COURSE-VIEW-SPEC §1.3).

    GET    /api/achievements/?offering_id=            the catalogue
    POST   /api/achievements/                         author one (staff)
    PATCH  /api/achievements/<id>/                    edit one (staff)
    DELETE /api/achievements/<id>/                    remove one (staff)
    GET    /api/achievements/awards/?offering_id=     who holds what
    GET    /api/achievements/mine/?offering_id=       the caller's own badges
    POST   /api/achievements/evaluate/                recompute the automatic ones

**Reads are for every member, writes are for staff.** The spec makes the *tab*
instructor-only, but a catalogue of criteria is a promise to the learner and
the badge the learner earned is theirs to see, so membership is the gate on
reads and ``course_access(...).is_staff`` on writes. A learner who calls the
authoring endpoints gets a 403, and the learner's own progress is answered by
``mine``, which never returns another student's row.

**The roster of recipients is a bulk record read** (staff-only), so it draws
the FERPA bulk-read budget and is audited like the progress report. ``mine``
reads the caller's own record and needs neither.
"""

from __future__ import annotations

import logging

from django.shortcuts import get_object_or_404
from django.utils.text import slugify
from rest_framework import serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from academic.models import Achievement, CourseOffering, Enrollment
from academic.services import achievements_service
from academic.services.course_access import course_access, course_id_for_offering
from core_platform.audit import AuditEventAction
from core_platform.ferpa_guard import guard_record_bulk_access
from core_platform.rbac import Permission, require_perm

from .education_record_views import _audit

logger = logging.getLogger(__name__)


class AchievementInputSerializer(serializers.Serializer):
    """
    The authoring payload.

    Deliberately not a ModelSerializer: the response for every read is the
    service's own dict (one shape for the catalogue, the awards and the
    progress list), so a model serializer here would be a second definition of
    the same row that could drift from the first.
    """

    name = serializers.CharField(max_length=120)
    code = serializers.SlugField(max_length=64, required=False, allow_blank=True)
    description = serializers.CharField(required=False, allow_blank=True, default="")
    criterion = serializers.ChoiceField(choices=Achievement.Criterion.choices)
    threshold = serializers.DecimalField(
        max_digits=5,
        decimal_places=2,
        required=False,
        allow_null=True,
        default=None,
    )
    points = serializers.IntegerField(required=False, min_value=0, max_value=1000, default=0)
    icon = serializers.ChoiceField(
        choices=[(i, i) for i in Achievement.ICONS],
        required=False,
        default="star",
    )
    is_active = serializers.BooleanField(required=False, default=True)


def _resolve_offering(request, *, staff_required: bool):
    """
    ``(offering, access, error_response)`` for an offering-scoped request.

    Membership for reads, staff standing for writes, and a 403 — never an empty
    200 — when the caller names a course they are not in: an empty catalogue
    would say the course has no achievements, which is a different answer.
    """
    offering_id = request.query_params.get("offering_id") or request.data.get("offering_id")
    if not offering_id:
        return (
            None,
            None,
            Response(
                {"detail": "offering_id is required."},
                status=status.HTTP_400_BAD_REQUEST,
            ),
        )
    offering = get_object_or_404(
        CourseOffering.objects.select_related("course", "term"),
        pk=offering_id,
    )
    course_id = course_id_for_offering(offering.id)
    access = course_access(request.user, course_id) if course_id else None
    if access is None or not access.is_member:
        return (
            None,
            None,
            Response(
                {"detail": "You do not have access to this course."},
                status=status.HTTP_403_FORBIDDEN,
            ),
        )
    if staff_required and not access.is_staff:
        return (
            None,
            None,
            Response(
                {"detail": "Only course staff can manage achievements."},
                status=status.HTTP_403_FORBIDDEN,
            ),
        )
    return offering, access, None


class AchievementViewSet(viewsets.ViewSet):
    """Course achievements: catalogue, awards, the caller's own progress."""

    permission_classes = [IsAuthenticated]

    # ── catalogue ───────────────────────────────────────────────────────────

    @require_perm(Permission.COURSE_VIEW)
    def list(self, request):
        offering, access, error = _resolve_offering(request, staff_required=False)
        if error:
            return error
        include_inactive = access.is_staff and bool(request.query_params.get("include_inactive"))
        return Response(
            {
                "offering_id": offering.id,
                "can_manage": bool(access.is_staff),
                "results": achievements_service.catalogue(
                    offering,
                    include_inactive=include_inactive,
                ),
            }
        )

    @require_perm(Permission.COURSE_EDIT)
    def create(self, request):
        offering, _access, error = _resolve_offering(request, staff_required=True)
        if error:
            return error
        payload = AchievementInputSerializer(data=request.data)
        payload.is_valid(raise_exception=True)

        data = payload.validated_data
        code = (data.get("code") or "").strip() or slugify(data["name"])[:64]
        if not code:
            return Response(
                {"detail": "A code could not be derived; supply one explicitly."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if Achievement.objects.filter(offering=offering, code=code).exists():
            return Response(
                {"detail": f"'{code}' is already used in this course."},
                status=status.HTTP_409_CONFLICT,
            )

        achievement = Achievement(
            offering=offering,
            code=code,
            created_by=request.user,
            **{key: value for key, value in data.items() if key != "code"},
        )
        return self._save(achievement, created=True)

    @require_perm(Permission.COURSE_EDIT)
    def partial_update(self, request, pk=None):
        achievement = get_object_or_404(Achievement, pk=pk)
        # The row names its own offering, so the offering is not taken from the
        # payload: a PATCH cannot move an achievement into another course.
        _offering, _access, error = _staff_for_achievement(request, achievement)
        if error:
            return error

        payload = AchievementInputSerializer(data=request.data, partial=True)
        payload.is_valid(raise_exception=True)
        for key, value in payload.validated_data.items():
            if key == "code":
                continue
            setattr(achievement, key, value)
        return self._save(achievement, created=False)

    @require_perm(Permission.COURSE_EDIT)
    def destroy(self, request, pk=None):
        achievement = get_object_or_404(Achievement, pk=pk)
        _offering, _access, error = _staff_for_achievement(request, achievement)
        if error:
            return error
        code = achievement.code
        offering_id = achievement.offering_id
        # Cascade takes the awards with it: deleting a criterion deletes the
        # claim it made. The audit row keeps the fact that it existed.
        achievement.delete()
        _audit(
            actor=request.user,
            action=AuditEventAction.USER_RECORD_ACCESSED,
            target_type="achievement",
            target_id=0,
            metadata={
                "record_type": "achievement_deleted",
                "offering_id": offering_id,
                "code": code,
            },
        )
        return Response(status=status.HTTP_204_NO_CONTENT)

    def _save(self, achievement, *, created: bool):
        try:
            achievement.full_clean()
        except Exception as exc:  # Django ValidationError
            messages = getattr(exc, "message_dict", None) or {
                "detail": getattr(exc, "messages", [str(exc)])
            }
            return Response(messages, status=status.HTTP_400_BAD_REQUEST)
        achievement.save()
        return Response(
            achievements_service.serialize_achievement(achievement),
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )

    # ── awards ──────────────────────────────────────────────────────────────

    @require_perm(Permission.COURSE_VIEW)
    @action(detail=False, methods=["get"])
    def awards(self, request):
        """Who holds what. Staff see the roster; a learner sees only their own."""
        offering, access, error = _resolve_offering(request, staff_required=False)
        if error:
            return error

        if not access.is_staff:
            return Response(
                {
                    "offering_id": offering.id,
                    "scope": "self",
                    "results": achievements_service.awards_for(offering, student=request.user),
                }
            )

        frequency = guard_record_bulk_access(request.user, request)
        student_id = request.query_params.get("student_id")
        rows = achievements_service.awards_for(
            offering,
            student=student_id or None,
            include_revoked=bool(request.query_params.get("include_revoked")),
        )
        _audit(
            actor=request.user,
            action=AuditEventAction.USER_RECORD_ACCESSED,
            target_type="user",
            target_id=request.user.id,
            metadata={
                "record_type": "achievement_awards",
                "scope": "offering",
                "offering_id": offering.id,
                "access_frequency": frequency,
            },
        )
        return Response(
            {
                "offering_id": offering.id,
                "scope": "offering",
                "results": rows,
            }
        )

    # ── the caller's own badges ─────────────────────────────────────────────

    @require_perm(Permission.COURSE_VIEW)
    @action(detail=False, methods=["get"])
    def mine(self, request):
        """
        The caller's own badges and their distance from the rest.

        Own-record read: no FERPA bulk budget. A staff member who is not
        enrolled gets ``enrolled: false`` rather than an empty catalogue — the
        difference between "you have earned nothing" and "there is nothing
        here for you to earn".
        """
        offering, _access, error = _resolve_offering(request, staff_required=False)
        if error:
            return error

        enrollment = (
            Enrollment.objects.filter(
                course_offering=offering,
                student=request.user,
                status__in=("active", "completed"),
            )
            .order_by("-id")
            .first()
        )
        if enrollment is None:
            return Response(
                {
                    "offering_id": offering.id,
                    "enrolled": False,
                    "held": [],
                    "in_progress": [],
                }
            )

        items = achievements_service.progress_for(enrollment)
        return Response(
            {
                "offering_id": offering.id,
                "enrolled": True,
                "enrollment_id": enrollment.id,
                "held": [row for row in items if row["held"]],
                "in_progress": [row for row in items if not row["held"]],
            }
        )

    # ── recompute ───────────────────────────────────────────────────────────

    @require_perm(Permission.COURSE_EDIT)
    @action(detail=False, methods=["post"])
    def evaluate(self, request):
        """
        Recompute the automatic awards for the offering.

        Explicit rather than implicit-on-read: a recomputation can revoke a
        badge, and a badge disappearing because somebody opened a page is not
        an event anybody can explain afterwards. The summary is audited.
        """
        offering, _access, error = _resolve_offering(request, staff_required=True)
        if error:
            return error

        summary = achievements_service.evaluate_offering(offering)
        _audit(
            actor=request.user,
            action=AuditEventAction.USER_RECORD_ACCESSED,
            target_type="user",
            target_id=request.user.id,
            metadata={
                "record_type": "achievement_evaluation",
                "scope": "offering",
                "offering_id": offering.id,
                "granted": summary["granted"],
                "revoked": summary["revoked"],
                "restored": summary["restored"],
            },
        )
        return Response({"offering_id": offering.id, **summary})


def _staff_for_achievement(request, achievement):
    """The same gate as ``_resolve_offering``, for a row that names its own."""
    offering = achievement.offering
    course_id = course_id_for_offering(offering.id)
    access = course_access(request.user, course_id) if course_id else None
    if access is None or not access.is_member:
        return (
            None,
            None,
            Response(
                {"detail": "You do not have access to this course."},
                status=status.HTTP_403_FORBIDDEN,
            ),
        )
    if not access.is_staff:
        return (
            None,
            None,
            Response(
                {"detail": "Only course staff can manage achievements."},
                status=status.HTTP_403_FORBIDDEN,
            ),
        )
    return offering, access, None
