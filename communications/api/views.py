from django.utils import timezone
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from communications.api.serializers import InAppNotificationSerializer, TenantFileSerializer
from communications.models import InAppNotification, TenantFile
from core_platform.rbac import Permission, require_perm


class NotificationViewSet(viewsets.ReadOnlyModelViewSet):
    """User-scoped in-app notifications.

    GET  /api/notifications/          — list current user's notifications
    GET  /api/notifications/{id}/     — get a single notification
    POST /api/notifications/unread_count/   — count unread
    POST /api/notifications/{id}/mark_read/ — mark one as read
    POST /api/notifications/mark_all_read/  — mark all as read
    """

    serializer_class = InAppNotificationSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return InAppNotification.objects.filter(recipient=self.request.user).select_related(
            "recipient"
        )

    @action(detail=False, methods=["get"])
    def unread_count(self, request):
        count = self.get_queryset().filter(is_read=False).count()
        return Response({"unread_count": count})

    @action(detail=True, methods=["post"])
    def mark_read(self, request, pk=None):
        notification = self.get_object()
        if not notification.is_read:
            notification.is_read = True
            notification.read_at = timezone.now()
            notification.save(update_fields=["is_read", "read_at"])
        return Response(InAppNotificationSerializer(notification).data)

    @action(detail=False, methods=["post"])
    def mark_all_read(self, request):
        updated = (
            self.get_queryset()
            .filter(is_read=False)
            .update(
                is_read=True,
                read_at=timezone.now(),
            )
        )
        return Response({"marked_read": updated})


class TenantFileViewSet(viewsets.ReadOnlyModelViewSet):
    """Admin-accessible file inventory for the current tenant.

    GET /api/files/  — list all files (paginated)
    GET /api/files/{id}/  — get file metadata
    GET /api/files/stats/ — total count and total size
    """

    serializer_class = TenantFileSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return TenantFile.objects.select_related("uploaded_by").order_by("-created_at")

    @require_perm(Permission.TENANT_MANAGE)
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @require_perm(Permission.TENANT_MANAGE)
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)

    @action(detail=False, methods=["get"])
    def stats(self, request):
        from django.db.models import Count, Sum

        qs = self.get_queryset()
        agg = qs.aggregate(
            total_files=Count("id"),
            total_size=Sum("file_size"),
        )
        return Response(
            {
                "total_files": agg["total_files"] or 0,
                "total_size_bytes": agg["total_size"] or 0,
            }
        )
