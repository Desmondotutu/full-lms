"""
DRF ViewSet for Announcements — tenant-scoped posts.

Tenant admins can create tenant-wide announcements. Instructors can create
course-level announcements for courses they teach. All authenticated users
can list/view their visible announcements.
"""
from django.db.models import Q
from rest_framework import filters, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from academic.api.course_access_permissions import IsCourseMember
from academic.models import Announcement
from academic.services.announcement_service import (
    promote_due_announcements,
    publish_now,
    student_visible_q,
    sync_after_save,
)
from academic.services.course_access import accessible_course_ids
from core_platform.rbac import Permission, require_perm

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
        # Check-on-read promotion: a scheduled announcement whose time has
        # arrived goes live (and notifies) even if the cron command has
        # not run yet. Cheap when nothing is due (one indexed query).
        try:
            promote_due_announcements()
        except Exception:  # noqa: BLE001 - promotion must not break reads
            import logging
            logging.getLogger(__name__).exception(
                "Due-announcement promotion failed on read")
        qs = super().get_queryset()
        # Filter by scope
        scope = self.request.query_params.get("scope", "all")
        if scope == "institution":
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
        # Students (and other non-staff roles) see only live announcements:
        # published and not scheduled for a future publish_at.
        if self.request.user.role not in ("institution_admin", "platform_admin", "instructor"):
            qs = qs.filter(student_visible_q())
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

    @require_perm(Permission.COURSE_EDIT)
    def create(self, request, *args, **kwargs):
        return super().create(request, *args, **kwargs)

    def perform_create(self, serializer):
        announcement = serializer.save(author=self.request.user)
        sync_after_save(announcement, was_published=False, old_publish_at=None)

    def perform_update(self, serializer):
        old = self.get_object()
        was_published, old_publish_at = old.is_published, old.publish_at
        announcement = serializer.save()
        sync_after_save(
            announcement, was_published=was_published,
            old_publish_at=old_publish_at,
        )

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
        announcement = publish_now(self.get_object())
        serializer = self.get_serializer(announcement)
        return Response(serializer.data)

    @action(detail=True, methods=["post"])
    @require_perm(Permission.COURSE_EDIT)
    def unpublish(self, request, pk=None):
        """POST /announcements/{id}/unpublish/ — unpublish the announcement."""
        announcement = self.get_object()
        announcement.is_published = False
        announcement.published_at = None
        announcement.notifications_sent_at = None
        announcement.save(update_fields=[
            "is_published", "published_at", "notifications_sent_at"])
        serializer = self.get_serializer(announcement)
        return Response(serializer.data)
