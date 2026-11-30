"""
DRF ViewSet for Announcements — tenant-scoped posts.

Tenant admins can create tenant-wide announcements. Instructors can create
course-level announcements for courses they teach. All authenticated users
can list/view their visible announcements.
"""
from rest_framework import viewsets, status, filters
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from django.db.models import Q
from django.utils import timezone

from academic.models import Announcement
from core_platform.rbac import require_perm, Permission
from academic.services.course_access import accessible_course_ids
from academic.api.course_access_permissions import IsCourseMember

from .announcement_serializers import AnnouncementSerializer


class AnnouncementViewSet(viewsets.ModelViewSet):
    """CRUD for Announcements with publish/unpublish workflow."""
    queryset = Announcement.objects.select_related("author", "course_offering__course").all()
    serializer_class = AnnouncementSerializer
    permission_classes = [IsAuthenticated, IsCourseMember]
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
        # Filter by *course* — every offering of it. The course view needs
        # this because a course can run several sections, and a tab scoped
        # to one section would silently drop the others' announcements.
        course_id = self.request.query_params.get("course_id")
        if course_id:
            qs = qs.filter(course_offering__course_id=course_id)
        # Only published for non-admin users
        if self.request.user.role not in ("institution_admin", "instructor"):
            qs = qs.filter(is_published=True)
        # Course announcements are visible only to members of that course.
        # Tenant-wide ones are not course-scoped, so they stay for everyone
        # in the tenant — restrict_to_member_courses would drop them.
        user = self.request.user
        ids = accessible_course_ids(user)
        if ids is not None:
            qs = qs.filter(
                Q(tenant_wide=True) | Q(course_offering__course_id__in=ids)
            )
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
