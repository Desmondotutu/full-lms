"""
Phase F API — the "what is left" bundle:

- SCORM runtime: player session updates + rollup analytics (row #18)
- Content-item chat linking (per-item auto-linked channels)
- Notification channel preferences + daily digest
- Offering 'complete' read-only freeze enforcement (serializer level)
"""

import logging

from django.core.exceptions import ValidationError
from rest_framework import serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from academic.api.phase_e_views import _audit
from academic.models import CourseOffering, SCORMAttempt, SCORMPackage
from academic.models.chat import ChatChannel
from academic.models.course import ContentItem
from academic.services import chat_link_service, scorm_service
from academic.services.content_delivery_service import is_course_staff
from academic.services.digest_service import build_digest, render_digest_text

logger = logging.getLogger(__name__)


# ── Offering freeze (roadmap: 'complete' read-only enforcement) ──────────────


def _offering_staff(user, offering) -> bool:
    if not user or not user.is_authenticated:
        return False
    if user.role == "institution_admin":
        return True
    return user.id == offering.instructor_id or is_course_staff(user, offering.course)


class OfferingFreezeMixin:
    """
    Reject edits to offerings whose status is 'complete' (read-only
    archive state). Mix into CourseOfferingViewSet so PUT/PATCH/DELETE
    fail with 409 once a term is wrapped up.
    """

    FROZEN_DETAIL = (
        "This offering is marked complete and is read-only. Reopen the offering to make changes."
    )

    def _frozen_response(self):
        obj = self.get_object()
        if getattr(obj, "status", "") == "complete":
            return Response(
                {
                    "detail": self.FROZEN_DETAIL,
                    "offering_id": obj.id,
                },
                status=status.HTTP_409_CONFLICT,
            )
        return None

    def update(self, request, *args, **kwargs):
        blocked = self._frozen_response()
        if blocked is not None:
            return blocked
        return super().update(request, *args, **kwargs)

    def partial_update(self, request, *args, **kwargs):
        blocked = self._frozen_response()
        if blocked is not None:
            return blocked
        return super().partial_update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        blocked = self._frozen_response()
        if blocked is not None:
            return blocked
        return super().destroy(request, *args, **kwargs)


# ── SCORM runtime (row #18) ──────────────────────────────────────────────────


class SCORMRuntimeViewSet(viewsets.ViewSet):
    """
    Player-facing SCORM runtime + instructor rollup.

    PUT  /api/scorm-runtime/{package_id}/commit/
         {completion_status?, success_status?, score_raw?, session_seconds?}
    GET  /api/scorm-runtime/{package_id}/rollup/      (staff only)
    """

    @action(detail=True, methods=["put", "post"], url_path="commit")
    def commit(self, request, pk=None):
        package = SCORMPackage.objects.filter(pk=pk).first()
        if package is None:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        data = request.data or {}
        try:
            attempt = scorm_service.record_runtime(
                package=package,
                student=request.user,
                completion_status=data.get("completion_status"),
                success_status=data.get("success_status"),
                score_raw=data.get("score_raw"),
                session_seconds=data.get("session_seconds"),
            )
        except ValidationError as exc:
            return Response(
                {"detail": exc.messages},
                status=status.HTTP_400_BAD_REQUEST,
            )
        _audit(
            request.user, "scorm.runtime_commit", package, {"completion": attempt.completion_status}
        )
        return Response(self._serialize(attempt))

    @action(detail=True, methods=["get"], url_path="rollup")
    def rollup(self, request, pk=None):
        package = SCORMPackage.objects.select_related("course").filter(pk=pk).first()
        if package is None:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        offering = (
            CourseOffering.objects.filter(
                course=package.course,
            )
            .order_by("-id")
            .first()
        )
        if offering is None or not _offering_staff(request.user, offering):
            return Response(
                {"detail": "Only course staff can view SCORM rollups."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return Response(
            {
                "package_id": package.id,
                "title": package.title,
                "attempts": [
                    {
                        "student": a.student_id,
                        "student_name": (a.student.get_full_name() if a.student else ""),
                        "completion_status": a.completion_status,
                        "success_status": a.success_status,
                        "score_raw": str(a.score_raw) if a.score_raw is not None else None,
                        "session_seconds": a.session_seconds,
                        "updated_at": a.updated_at,
                    }
                    for a in package.attempts.select_related("student")
                ],
            }
        )

    @action(detail=False, methods=["get"], url_path="offering-rollup")
    def offering_rollup(self, request):
        offering_id = request.query_params.get("offering_id")
        offering = CourseOffering.objects.filter(pk=offering_id).first()
        if offering is None:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        if not _offering_staff(request.user, offering):
            return Response(
                {"detail": "Only course staff can view SCORM rollups."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return Response(
            {
                "offering_id": offering.id,
                "packages": scorm_service.rollup_for_offering(offering),
            }
        )

    @staticmethod
    def _serialize(a: SCORMAttempt) -> dict:
        return {
            "id": a.id,
            "package": a.package_id,
            "student": a.student_id,
            "completion_status": a.completion_status,
            "success_status": a.success_status,
            "score_raw": str(a.score_raw) if a.score_raw is not None else None,
            "session_seconds": a.session_seconds,
            "started_at": a.started_at,
            "updated_at": a.updated_at,
        }


# ── Content-item chat linking ────────────────────────────────────────────────


class ItemChatLinkViewSet(viewsets.ViewSet):
    """
    Per-item discussion channels (auto-linked).

    GET  /api/item-chat/{item_id}/   — the linked channel (if any)
    POST /api/item-chat/             — create/link it, body {item_id} (staff)
    """

    def _item(self, item_id):
        return (
            ContentItem.objects.select_related(
                "module__course",
            )
            .filter(pk=item_id)
            .first()
        )

    def retrieve(self, request, pk=None):
        item = self._item(pk)
        if item is None:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        channel = chat_link_service.find_item_channel(item)
        if channel is None:
            return Response({"linked": False, "channel": None})
        return Response({"linked": True, "channel": self._channel_payload(channel)})

    def create(self, request):
        item = self._item(request.data.get("item_id"))
        if item is None:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        if item.content_type != "activity":
            return Response(
                {"detail": "Only 'activity' items support discussion channels."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not _offering_staff_of_course(request.user, item.module.course):
            return Response(
                {"detail": "Only course staff can link discussions."},
                status=status.HTTP_403_FORBIDDEN,
            )
        channel = chat_link_service.ensure_item_channel(item, actor=request.user)
        _audit(request.user, "chat.item_channel_linked", item, {"channel_id": channel.id})
        return Response(
            {"linked": True, "channel": self._channel_payload(channel)},
            status=status.HTTP_201_CREATED,
        )

    @staticmethod
    def _channel_payload(channel: ChatChannel) -> dict:
        return {
            "id": channel.id,
            "name": channel.name,
            "offering": channel.offering_id,
            "description": channel.description,
        }


def _offering_staff_of_course(user, course) -> bool:
    if not user or not user.is_authenticated:
        return False
    if user.role == "institution_admin":
        return True
    return is_course_staff(user, course)


# ── Notification preferences + digest ────────────────────────────────────────

NOTIFICATION_EVENT_KEYS = [
    "grade_posted",
    "announcement",
    "enrollment",
    "add_drop",
    "deadline",
    "system",
]

CHANNEL_CHOICES = ["in_app", "email"]


class NotificationPreferenceSerializer(serializers.Serializer):
    """One row per notification event type per user."""

    event = serializers.ChoiceField(choices=NOTIFICATION_EVENT_KEYS)
    in_app = serializers.BooleanField(default=True)
    email = serializers.BooleanField(default=False)
    digest = serializers.BooleanField(
        default=False,
        help_text="Roll this event into the daily digest instead of immediate email.",
    )


class NotificationPreferenceViewSet(viewsets.ViewSet):
    """
    Per-user notification routing.

    GET /api/notification-preferences/            → all event rows
    PUT /api/notification-preferences/{event}/    → upsert one row
    GET /api/notification-preferences/digest/     → today's digest payload
    """

    permission_classes = [IsAuthenticated]

    def list(self, request):
        stored = request.user.notification_preferences or {}
        return Response(
            [
                {
                    "event": event,
                    "in_app": bool(row.get("in_app", True)),
                    "email": bool(row.get("email", False)),
                    "digest": bool(row.get("digest", False)),
                }
                for event in NOTIFICATION_EVENT_KEYS
                for row in [stored.get(event) or {}]
            ]
        )

    def update(self, request, pk=None):
        event = pk or ""
        if event not in NOTIFICATION_EVENT_KEYS:
            return Response(
                {"detail": f"Unknown notification event '{event}'."},
                status=status.HTTP_404_NOT_FOUND,
            )
        serializer = NotificationPreferenceSerializer(
            data=request.data,
            partial=True,
        )
        serializer.is_valid(raise_exception=True)
        stored = dict(request.user.notification_preferences or {})
        current = stored.get(event) or {}
        current.update(
            {
                "in_app": serializer.validated_data.get("in_app", current.get("in_app", True)),
                "email": serializer.validated_data.get("email", current.get("email", False)),
                "digest": serializer.validated_data.get("digest", current.get("digest", False)),
            }
        )
        stored[event] = current
        request.user.notification_preferences = stored
        request.user.save(update_fields=["notification_preferences"])
        return Response({"event": event, **current})

    @action(detail=False, methods=["get"], url_path="digest")
    def digest(self, request):
        digest = build_digest(request.user)
        return Response({**digest, "text": render_digest_text(digest)})
