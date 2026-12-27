"""
DRF ViewSets for course group chat (TG-6.1).

Endpoints (mounted under /api/):
- /api/chat/channels/                    list/create channels
- /api/chat/channels/{id}/               retrieve/update/deactivate
- /api/chat/channels/{id}/messages/      list + post messages (polling)
- /api/chat/channels/{id}/members/       list explicit members
- /api/chat/channels/{id}/set_members/   replace member list (staff)
- /api/chat/messages/{id}/               delete (soft) a message
- /api/chat/messages/{id}/pin/           pin/unpin a message

Access model:
- Staff (primary instructor / TeachingAssignments) manage channels in their
  offerings and can read everything in them.
- Students see `all_students` channels of offerings they're enrolled in and
  `selected_members` channels they've been explicitly added to.
"""
from datetime import timedelta

from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from academic.models import (
    ChatChannel,
    ChatChannelMember,
    ChatMessage,
    CourseOffering,
)
from core_platform.rbac import Permission, require_perm
from academic.services import chat_service
from .chat_serializers import (
    ChatChannelSerializer,
    ChatChannelMemberSerializer,
    ChatMessageSerializer,
)


class ChatChannelViewSet(viewsets.ModelViewSet):
    """CRUD for instructor-configured chat channels."""

    serializer_class = ChatChannelSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        user = self.request.user
        ids = chat_service.visible_channel_ids(user)
        qs = ChatChannel.objects.filter(id__in=ids).select_related(
            "offering__course", "created_by"
        )
        offering_id = self.request.query_params.get("offering")
        if offering_id:
            qs = qs.filter(offering_id=offering_id)
        return qs

    @require_perm(Permission.COURSE_VIEW)
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @require_perm(Permission.COURSE_VIEW)
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)

    @require_perm(Permission.COURSE_EDIT)
    def create(self, request, *args, **kwargs):
        return super().create(request, *args, **kwargs)

    @require_perm(Permission.COURSE_EDIT)
    def update(self, request, *args, **kwargs):
        return super().update(request, *args, **kwargs)

    @require_perm(Permission.COURSE_EDIT)
    def partial_update(self, request, *args, **kwargs):
        return super().partial_update(request, *args, **kwargs)

    @require_perm(Permission.COURSE_EDIT)
    def destroy(self, request, *args, **kwargs):
        # Soft-delete: channels are deactivated rather than removed so the
        # message history stays auditable.
        channel = self.get_object()
        channel.is_active = False
        channel.save(update_fields=["is_active"])
        return Response(status=status.HTTP_204_NO_CONTENT)

    def perform_create(self, serializer):
        offering = serializer.validated_data["offering"]
        user = self.request.user
        if user.role != "institution_admin" and not chat_service.is_offering_staff(user, offering):
            self.permission_denied(
                self.request,
                message="Only teaching staff of this offering can create channels.",
            )
        serializer.save(created_by=user)

    def perform_update(self, serializer):
        offering = serializer.instance.offering
        user = self.request.user
        if user.role != "institution_admin" and not chat_service.is_offering_staff(user, offering):
            self.permission_denied(
                self.request,
                message="Only teaching staff of this offering can edit channels.",
            )
        serializer.save()

    @action(detail=False, methods=["post"])
    def dm(self, request):
        """POST /chat/channels/dm/ {offering, user_id} — open/create a DM."""
        offering = get_object_or_404(
            CourseOffering, pk=request.data.get("offering"),
        )
        try:
            channel = chat_service.open_dm(
                offering=offering,
                user=request.user,
                other_user_id=int(request.data.get("user_id")),
            )
        except (TypeError, ValueError):
            return Response(
                {"detail": "user_id must be an integer."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        except Exception as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(ChatChannelSerializer(channel).data)

    # ── Members ────────────────────────────────────────────────────────

    @action(detail=True, methods=["get"])
    def members(self, request, pk=None):
        """GET /chat/channels/{id}/members/ — explicit member rows."""
        channel = self.get_object()
        if not chat_service.user_can_read_channel(request.user, channel):
            return Response(status=status.HTTP_403_FORBIDDEN)
        qs = ChatChannelMember.objects.filter(channel=channel).select_related(
            "user", "added_by"
        )
        page = self.paginate_queryset(qs)
        ser = ChatChannelMemberSerializer(page if page is not None else qs, many=True)
        if page is not None:
            return self.get_paginated_response(ser.data)
        return Response(ser.data)

    @action(detail=True, methods=["post"])
    @require_perm(Permission.COURSE_EDIT)
    def set_members(self, request, pk=None):
        """POST /chat/channels/{id}/set_members/ {user_ids: [...]} (staff only)."""
        channel = self.get_object()
        if not chat_service.user_can_moderate(request.user, channel):
            return Response(
                {"detail": "Only course staff can manage channel members."},
                status=status.HTTP_403_FORBIDDEN,
            )
        user_ids = request.data.get("user_ids")
        if not isinstance(user_ids, list) or not all(
            isinstance(uid, int) for uid in user_ids
        ):
            return Response(
                {"detail": "user_ids must be a list of integers."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            chat_service.set_members(
                channel=channel, user_ids=user_ids, actor=request.user,
            )
        except Exception as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response({"member_ids": sorted(user_ids)})

    # ── Messages ───────────────────────────────────────────────────────

    @action(detail=True, methods=["get", "post"])
    def messages(self, request, pk=None):
        """
        GET  /chat/channels/{id}/messages/?after=<id>&hours=<n> — polling feed.
        POST /chat/channels/{id}/messages/ {body: "..."} — send a message.
        """
        channel = self.get_object()
        if not chat_service.user_can_read_channel(request.user, channel):
            return Response(status=status.HTTP_403_FORBIDDEN)

        if request.method == "POST":
            if not chat_service.user_can_post_in_channel(request.user, channel):
                return Response(status=status.HTTP_403_FORBIDDEN)
            try:
                msg = chat_service.send_message(
                    channel=channel,
                    author=request.user,
                    body=request.data.get("body", ""),
                )
            except Exception as exc:
                return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
            return Response(
                ChatMessageSerializer(msg).data, status=status.HTTP_201_CREATED
            )

        qs = ChatMessage.objects.filter(channel=channel).select_related(
            "author", "deleted_by"
        )
        after = request.query_params.get("after")
        if after:
            try:
                qs = qs.filter(id__gt=int(after))
            except (TypeError, ValueError):
                return Response(
                    {"detail": "after must be an integer message id."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        hours = request.query_params.get("hours")
        if hours:
            try:
                qs = qs.filter(
                    created_at__gte=timezone.now() - timedelta(hours=int(hours))
                )
            except (TypeError, ValueError):
                return Response(
                    {"detail": "hours must be an integer."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        # Latest window, ascending for display: the default first page
        # hid every message past page 1, so new messages never appeared.
        try:
            limit = min(max(int(request.query_params.get("limit", 200)), 1), 500)
        except (TypeError, ValueError):
            limit = 200
        total = qs.count()
        latest = list(qs.order_by("-id")[:limit])
        latest.reverse()
        # Keep the paginated envelope existing clients/tests expect.
        return Response({
            "count": total,
            "next": None,
            "previous": None,
            "results": ChatMessageSerializer(latest, many=True).data,
        })


class ChatMessageViewSet(viewsets.GenericViewSet):
    """Moderation actions on individual messages."""

    queryset = ChatMessage.objects.all().select_related("channel", "author")
    serializer_class = ChatMessageSerializer
    permission_classes = [IsAuthenticated]

    def get_object(self):
        obj = super().get_object()
        # Any member of the parent channel may act on their own messages;
        # moderation rights are checked per-action below.
        if not chat_service.user_can_read_channel(self.request.user, obj.channel):
            self.permission_denied(self.request)
        return obj

    def destroy(self, request, pk=None):
        """DELETE /chat/messages/{id}/ — soft-delete (author or staff)."""
        message = self.get_object()
        try:
            chat_service.delete_message(message=message, actor=request.user)
        except Exception as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(ChatMessageSerializer(message).data)

    @action(detail=True, methods=["post"])
    def pin(self, request, pk=None):
        """POST /chat/messages/{id}/pin/ {pinned: bool} — staff only."""
        message = self.get_object()
        try:
            chat_service.set_pinned(
                message=message,
                actor=request.user,
                pinned=bool(request.data.get("pinned", True)),
            )
        except Exception as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(ChatMessageSerializer(message).data)
