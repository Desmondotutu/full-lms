from django.db import models
from django.conf import settings


class InAppGuidance(models.Model):
    """Admin-authored in-app guidance (T-GD-01 — Adopt replacement).

    Three kinds, all targeting a named screen:
      - tooltip:  a short hint anchored to a UI element (selector).
      - walkthrough: an ordered series of steps (a tour).
      - message:  a one-off in-app message/banner.

    ``roles`` narrows who sees it (empty = all authenticated users). Usage
    insight dashboards are a later phase, not v1.
    """

    class Kind(models.TextChoices):
        TOOLTIP = "tooltip", "Tooltip"
        WALKTHROUGH = "walkthrough", "Walkthrough"
        MESSAGE = "message", "Message"

    title = models.CharField(max_length=255)
    kind = models.CharField(max_length=20, choices=Kind.choices, default=Kind.TOOLTIP)
    content = models.TextField(help_text="Body text / tooltip text.")
    # Target screen + optional CSS selector / step list (JSON).
    screen = models.CharField(max_length=200, help_text="e.g. '/gradebook'.")
    selector = models.CharField(max_length=200, blank=True)
    steps = models.JSONField(default=list, blank=True, help_text="Walkthrough steps.")
    roles = models.JSONField(default=list, blank=True, help_text="Role slugs; empty=all.")
    enabled = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="guidance_authored",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "in_app_guidance"
        ordering = ["screen", "id"]
        indexes = [
            models.Index(fields=["screen", "enabled"]),
        ]

    def __str__(self):
        return f"{self.title} ({self.get_kind_display()})"

    def applies_to(self, user) -> bool:
        """Does this guidance apply to ``user``?"""
        if not self.enabled:
            return False
        if not self.roles:
            return True
        return (user.role or "") in self.roles


class InAppNotification(models.Model):
    """Persistent in-app notification for a specific user within a tenant.

    Created by NotificationService._send_in_app() and consumed by the
    frontend notification bell / notification center.
    """

    class NotificationType(models.TextChoices):
        GENERAL = "general", "General"
        GRADE_POSTED = "grade_posted", "Grade Posted"
        ANNOUNCEMENT = "announcement", "Announcement"
        ENROLLMENT = "enrollment", "Enrollment Update"
        ADD_DROP = "add_drop", "Add/Drop Request"
        FILE_SCANNED = "file_scanned", "File Scan Result"
        SYSTEM = "system", "System"
        # Sprint 27 (Blackboard mapping rows #20–22): aviation regulatory
        # routing — a credential lapse and a certificate event are not
        # "general" noise, and a dashboard filter that cannot tell them
        # apart is a dashboard that gets ignored.
        CURRENCY_EXPIRY = "currency_expiry", "Currency / Credential Expiry"
        CERTIFICATE_STATUS = "certificate_status", "Certificate Status"
        REGULATORY_DEADLINE = "regulatory_deadline", "Regulatory Deadline"

    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="in_app_notifications",
        db_constraint=False,
    )
    notification_type = models.CharField(
        max_length=30,
        choices=NotificationType.choices,
        default=NotificationType.GENERAL,
    )
    title = models.CharField(max_length=255)
    body = models.TextField()
    is_read = models.BooleanField(default=False)
    read_at = models.DateTimeField(null=True, blank=True)
    link_url = models.CharField(
        max_length=500,
        blank=True,
        help_text="Optional deep-link URL for the notification (e.g., /gradebook, /courses/5).",
    )
    metadata = models.JSONField(
        default=dict,
        blank=True,
        help_text="Arbitrary payload (course_id, offering_id, grade_value, etc.).",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "in_app_notifications"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["recipient", "is_read", "-created_at"]),
            models.Index(fields=["recipient", "notification_type"]),
        ]

    def __str__(self):
        return f"[{self.notification_type}] {self.title} → {self.recipient.email}"


class TenantFile(models.Model):
    """Track uploaded files in the database for audit, search, and cleanup.

    Provides visibility into what files exist, who uploaded them, and how
    much storage is being consumed.

    Name kept deliberately in the single-tenant cleanup (P3 item 9): this
    is a real table (``tenant_files``, migration 0002) behind a public
    read API (``GET /api/v1/files/``, ``TenantFileViewSet``), so renaming
    or removing it is a migration + API break, not a remnant sweep. The
    ``tenant_logo`` upload purpose likewise stays — it is a stored choice
    value. (Note: no upload path currently creates these records; the
    old docstring's FileService does not exist.)
    """

    class UploadPurpose(models.TextChoices):
        CONTENT_ITEM = "content_item", "Content Item"
        PROFILE_PICTURE = "profile_picture", "Profile Picture"
        TENANT_LOGO = "tenant_logo", "Tenant Logo"
        BULK_IMPORT = "bulk_import", "Bulk Import"
        DOCUMENT = "document", "General Document"
        OTHER = "other", "Other"

    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="uploaded_files",
    )
    file_key = models.CharField(
        max_length=500,
        unique=True,
        help_text="S3 object key (path within bucket), e.g. 'public/media/content_item/abc123_report.pdf'.",
    )
    original_filename = models.CharField(max_length=500)
    content_type = models.CharField(
        max_length=255,
        help_text="MIME type as reported at upload time.",
    )
    file_size = models.PositiveBigIntegerField(
        help_text="File size in bytes.",
    )
    upload_purpose = models.CharField(
        max_length=30,
        choices=UploadPurpose.choices,
        default=UploadPurpose.OTHER,
    )
    metadata = models.JSONField(
        default=dict,
        blank=True,
        help_text="Arbitrary context (content_item_id, offering_id, module_id, etc.).",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "tenant_files"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["uploaded_by", "-created_at"]),
            models.Index(fields=["upload_purpose"]),
        ]

    def __str__(self):
        return f"{self.original_filename} ({self.file_size:,} bytes)"

    @property
    def file_size_display(self) -> str:
        """Human-readable file size."""
        size = self.file_size
        for unit in ("B", "KB", "MB", "GB"):
            if size < 1024:
                return f"{size:.1f} {unit}"
            size /= 1024
        return f"{size:.1f} TB"


class AuditEvent(models.Model):
    """Append-only audit event with tamper-evident chained hashing.

    Created by AuditLogger.log(). Events are immutable at the application
    level — no update or delete operations are exposed.
    """

    class Severity(models.TextChoices):
        INFO = "info", "Info"
        WARNING = "warning", "Warning"
        ERROR = "error", "Error"
        CRITICAL = "critical", "Critical"

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="audit_events",
        db_constraint=False,
    )
    actor_email = models.CharField(max_length=254, help_text="Denormalized for query convenience.")
    actor_role = models.CharField(max_length=30)

    action = models.CharField(
        max_length=100,
        help_text="AuditEventAction value (e.g. 'course.created', 'auth.login_success').",
    )
    target_type = models.CharField(max_length=100, help_text="Resource type: course, user, enrollment, etc.")
    target_id = models.CharField(max_length=255, help_text="Resource identifier (stringified).")
    severity = models.CharField(max_length=20, choices=Severity.choices, default=Severity.INFO)

    before_state = models.JSONField(default=dict, blank=True)
    after_state = models.JSONField(default=dict, blank=True)
    metadata = models.JSONField(default=dict, blank=True)

    # Tamper-evident chain
    previous_hash = models.CharField(
        max_length=64,
        blank=True,
        help_text="SHA-256 hash of the previous event in this tenant's chain.",
    )
    event_hash = models.CharField(
        max_length=64,
        help_text="SHA-256 hash of this event (includes previous_hash).",
    )

    # Request context
    request_id = models.CharField(max_length=100, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = "audit_events"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["action", "-created_at"]),
            models.Index(fields=["target_type", "target_id"]),
            models.Index(fields=["actor", "-created_at"]),
            models.Index(fields=["severity", "-created_at"]),
        ]

    def __str__(self):
        return f"[{self.action}] {self.target_type}/{self.target_id} by {self.actor_email}"


class WebPushSubscription(models.Model):
    """A browser Web Push subscription (P1 item 12, audit F5).

    Lives in communications rather than collaboration (whose models module
    is owned elsewhere); the sender in ``collaboration.push`` reads it.
    Each subscription is mirrored by a ``collaboration.PushDevice`` row
    (platform=web, token=endpoint) so the existing PushDelivery queue —
    which hangs off PushDevice — covers web push without a second queue.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="web_push_subscriptions",
    )
    endpoint = models.URLField(max_length=512, unique=True)
    p256dh = models.CharField(max_length=255)
    auth = models.CharField(max_length=255)
    user_agent = models.CharField(max_length=255, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    last_seen_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "web_push_subscriptions"
        ordering = ["-updated_at"]
        indexes = [models.Index(fields=["user", "is_active"])]

    def __str__(self):
        return f"{self.user_id} web-push {self.endpoint[:48]}…"
