"""
Announcement model for tenant-level and course-level announcements.
"""
from django.db import models
from django.conf import settings


class Announcement(models.Model):
    """An announcement visible to users in a tenant."""

    # Scope: tenant-wide or course-specific
    tenant_wide = models.BooleanField(
        default=True,
        help_text="If True, visible to all users in the tenant. "
                  "If False, filtered to a specific course offering.",
    )
    course_offering = models.ForeignKey(
        "academic.CourseOffering",
        on_delete=models.CASCADE,
        null=True, blank=True,
        related_name="announcements",
    )

    title = models.CharField(max_length=255)
    body = models.TextField(help_text="HTML content of the announcement.")

    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="announcements",
    )

    is_pinned = models.BooleanField(default=False)
    is_published = models.BooleanField(default=False)

    # Scheduling (P1 item 11): when set in the future on a published
    # announcement, students do not see it until that instant; the publish
    # action sets it to now. ``published_at`` records when it actually went
    # live, which for a scheduled announcement is the promotion time.
    publish_at = models.DateTimeField(
        null=True, blank=True,
        help_text="Scheduled go-live time. Future + published = scheduled, "
                  "hidden from students until then.",
    )
    send_email_copy = models.BooleanField(
        default=False,
        help_text="Also email a copy to recipients when this publishes. "
                  "In-app notification is always sent.",
    )
    # Set once publish notifications have been dispatched, so check-on-read
    # promotion and the management command cannot double-notify. Cleared on
    # unpublish/reschedule so a later publish notifies again.
    notifications_sent_at = models.DateTimeField(null=True, blank=True)

    published_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-is_pinned", "-created_at"]

    def __str__(self):
        scope = "Tenant-wide" if self.tenant_wide else f"Course #{self.course_offering_id}"
        return f"[{scope}] {self.title}"
