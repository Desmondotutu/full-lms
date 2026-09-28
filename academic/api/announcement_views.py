"""
DRF ViewSet for Announcements — tenant-scoped posts.

Tenant admins can create tenant-wide announcements. Instructors can create
course-level announcements for courses they teach. All authenticated users
can list/view their visible announcements.
"""
from rest_framework import viewsets, status, filters
from rest_framework.decorators import action
from rest_framework.response import Response
from django.utils import timezone

from academic.models import Announcement
from core_platform.rbac import require_perm, Permission

from .announcement_serializers import AnnouncementSerializer


class AnnouncementViewSet(viewsets.ModelViewSet):
    """CRUD for Announcements with publish/unpublish workflow."""
    queryset = Announcement.objects.select_related("author", "course_offering__course").all()
    serializer_class = AnnouncementSerializer
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ["title", "body"]
    ordering_fields = ["created_at", "is_pinned", "title"]
    ordering = ["-is_pinned", "-created_at"]

    def get_queryset(self):
        qs = super().get_queryset()
        # Filter by scope
        scope = self.request.query_params.get("scope", "all")
        if scope == "tenant":
            qs = qs.filter(tenant_wide=True)
        elif scope == "course":
            qs = qs.filter(tenant_wide=False)
        # Filter by course
        offering_id = self.request.query_params.get("offering_id")
        if offering_id:
            qs = qs.filter(course_offering_id=offering_id)
        # Only published for non-admin users
        if self.request.user.role not in ("tenant_admin", "instructor"):
            qs = qs.filter(is_published=True)
        return qs

    @require_perm(Permission.COURSE_VIEW)
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @require_perm(Permission.COURSE_VIEW)
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)

    @require_perm(Permission.COURSE_CREATE)
    def create(self, request, *args, **kwargs):
        return super().create(request, *args, **kwargs)

    def perform_create(self, serializer):
        serializer.save(author=self.request.user)

    @require_perm(Permission.COURSE_EDIT)
    def update(self, request, *args, **kwargs):
        return super().update(request, *args, **kwargs)

    @require_perm(Permission.COURSE_EDIT)
    def partial_update(self, request, *args, **kwargs):
        return super().partial_update(request, *args, **kwargs)

    @require_perm(Permission.COURSE_EDIT)
    def destroy(self, request, *args, **kwargs):
        return super().destroy(request, *args, **kwargs)

    @action(detail=True, methods=["post"])
    @require_perm(Permission.COURSE_EDIT)
    def publish(self, request, pk=None):
        """POST /announcements/{id}/publish/ — publish the announcement."""
        announcement = self.get_object()
        announcement.is_published = True
        announcement.published_at = timezone.now()
        announcement.save(update_fields=["is_published", "published_at"])
        serializer = self.get_serializer(announcement)
        return Response(serializer.data)

    @action(detail=True, methods=["post"])
    @require_perm(Permission.COURSE_EDIT)
    def unpublish(self, request, pk=None):
        """POST /announcements/{id}/unpublish/ — unpublish the announcement."""
        announcement = self.get_object()
        announcement.is_published = False
        announcement.published_at = None
        announcement.save(update_fields=["is_published", "published_at"])
        serializer = self.get_serializer(announcement)
        return Response(serializer.data)
