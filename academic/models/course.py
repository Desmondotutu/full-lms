"""
TG-2.2: Course Catalog models

Course master records, prerequisites, course offerings per term,
instructor assignment, and course builder (modules/content).
"""
from django.conf import settings
from django.db import models
from django.core.exceptions import ValidationError


class Course(models.Model):
    """
    Course master record — the abstract definition of a course.
    A CourseOffering is created when this course is offered in a specific term.
    """

    LEVEL_CHOICES = [
        ("remedial", "Remedial"),
        ("undergraduate", "Undergraduate"),
        ("graduate", "Graduate"),
        ("doctoral", "Doctoral"),
        ("professional", "Professional"),
    ]

    institution = models.ForeignKey(
        "academic.Institution", on_delete=models.CASCADE, related_name="courses"
    )
    department = models.ForeignKey(
        "academic.Department", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="courses",
    )
    code = models.CharField(max_length=20, help_text="e.g. 'CS101'")
    title = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    learning_objectives = models.TextField(blank=True)

    credits = models.PositiveSmallIntegerField(default=3)
    level = models.CharField(max_length=20, choices=LEVEL_CHOICES, default="undergraduate")
    grading_scale = models.ForeignKey(
        "academic.GradingScale", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="courses",
    )

    # Prerequisites — M2M to self
    prerequisites = models.ManyToManyField(
        "self", symmetrical=False, blank=True,
        related_name="is_prerequisite_for",
        help_text="Courses that must be completed before enrolling in this one.",
    )
    co_requisites = models.ManyToManyField(
        "self", symmetrical=True, blank=True,
        help_text="Courses that must be taken concurrently.",
    )

    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("institution", "code")]
        ordering = ["institution", "code"]

    def __str__(self):
        return f"{self.code} — {self.title}"


class CourseFavorite(models.Model):
    """Per-user course favorites (Global Views spec §4): the star toggle on
    course cards; favorited courses render first under ``Favorites``."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="course_favorites",
    )
    course = models.ForeignKey(
        Course, on_delete=models.CASCADE, related_name="favorited_by",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [("user", "course")]
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.user} ♥ {self.course.code}"


class CourseOffering(models.Model):
    """
    A specific offering of a course in a term, with instructor and schedule.
    Students enroll in CourseOfferings, not Courses directly.
    """

    STATUS_CHOICES = [
        ("draft", "Draft"),
        ("open", "Open for Enrollment"),
        ("closed", "Closed"),
        ("complete", "Complete (read-only)"),
        ("cancelled", "Cancelled"),
    ]

    course = models.ForeignKey(
        Course, on_delete=models.CASCADE, related_name="offerings"
    )
    term = models.ForeignKey(
        "academic.Term", on_delete=models.CASCADE, related_name="course_offerings"
    )
    section = models.CharField(
        max_length=10, default="01",
        help_text="Section identifier within the term"
    )
    instructor = models.ForeignKey(
        "accounts.CustomUser", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="courses_taught",
        limit_choices_to={"role__in": ["instructor", "tenant_admin"]},
    )
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="draft")
    capacity = models.PositiveSmallIntegerField(default=30)
    waitlist_capacity = models.PositiveSmallIntegerField(default=0)

    # Schedule
    schedule_days = models.CharField(
        max_length=20, blank=True,
        help_text="e.g. 'MWF' or 'TuTh'"
    )
    schedule_start_time = models.TimeField(null=True, blank=True)
    schedule_end_time = models.TimeField(null=True, blank=True)
    location = models.CharField(max_length=255, blank=True)

    # Ultra-style course image/banner (Blackboard parity #8)
    banner_image = models.ImageField(
        upload_to="course_banners/", null=True, blank=True,
        help_text="Banner image shown on the course card (Ultra course picture).",
    )

    # Display Settings (Instructor Course View spec §7) — accessibility +
    # roster visibility live beside the images they describe.
    banner_alt_text = models.CharField(
        max_length=300, blank=True,
        help_text="Alternative text describing the banner for assistive technologies.",
    )
    banner_is_decorative = models.BooleanField(
        default=False,
        help_text="True hides the banner from assistive technologies (decorative).",
    )
    course_image = models.ImageField(
        upload_to="course_images/", null=True, blank=True,
        help_text="Square course image (Ultra course picture in card grids).",
    )
    course_image_alt_text = models.CharField(
        max_length=300, blank=True,
        help_text="Alternative text describing the course image.",
    )
    course_image_is_decorative = models.BooleanField(
        default=False,
        help_text="True hides the course image from assistive technologies.",
    )
    roster_visible_to_students = models.BooleanField(
        default=True,
        help_text="Whether enrolled learners can view the course roster (Instructor spec §4).",
    )

    # Self-enrollment with access code (Blackboard parity row #12)
    self_enrollment_enabled = models.BooleanField(
        default=False,
        help_text="Allow students to self-enroll directly (bypasses add/drop workflow).",
    )
    access_code = models.CharField(
        max_length=32, blank=True,
        help_text="Optional code required to self-enroll. Blank = no code needed.",
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("course", "term", "section")]
        ordering = ["term", "course__code", "section"]

    def __str__(self):
        return f"{self.course.code}-{self.section} ({self.term.code})"

    @property
    def enrollment_count(self):
        return self.enrollments.filter(status="active").count()

    @property
    def available_seats(self):
        return max(0, self.capacity - self.enrollment_count)

    @property
    def is_full(self):
        return self.enrollment_count >= self.capacity


# ---------------------------------------------------------------------------
# Course Builder — Modules and Content Items
# ---------------------------------------------------------------------------

class CourseModule(models.Model):
    """
    A module/unit within a course. Modules contain ordered content items.
    """

    course = models.ForeignKey(
        Course, on_delete=models.CASCADE, related_name="modules"
    )
    title = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    order = models.PositiveSmallIntegerField(default=0)
    is_published = models.BooleanField(default=False)
    # Release window (Blackboard parity #16 date-based release)
    release_at = models.DateTimeField(null=True, blank=True)
    hide_at = models.DateTimeField(null=True, blank=True)
    # Appearance (Blackboard parity #17)
    appearance = models.CharField(
        max_length=30, blank=True, default="",
        help_text="Optional UI style hint for this module (e.g. 'grid', 'list', 'highlight').",
    )
    is_required = models.BooleanField(
        default=True,
        help_text="Whether this module is required to complete the course.",
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["course", "order"]
        unique_together = [("course", "title")]

    def __str__(self):
        return f"{self.course.code} — Module {self.order}: {self.title}"


class ContentItem(models.Model):
    """
    A content item within a course module.

    Content types: rich text, video embed/link, document upload, external link,
    and embedded activity placeholder.
    """

    CONTENT_TYPE_CHOICES = [
        ("rich_text", "Rich Text"),
        ("video_embed", "Video Embed"),
        ("video_link", "Video Link"),
        ("document", "Document Upload"),
        ("link", "External Link"),
        ("activity", "Embedded Activity"),
    ]

    module = models.ForeignKey(
        CourseModule, on_delete=models.CASCADE, related_name="content_items"
    )
    title = models.CharField(max_length=255)
    content_type = models.CharField(max_length=20, choices=CONTENT_TYPE_CHOICES)
    order = models.PositiveSmallIntegerField(default=0)
    duration_minutes = models.PositiveSmallIntegerField(
        null=True, blank=True,
        help_text="Estimated time to complete this content item.",
    )

    # Rich text content
    body = models.TextField(blank=True, help_text="HTML content for rich_text type")

    # Media fields
    video_url = models.URLField(blank=True, help_text="Video embed/link URL")
    external_url = models.URLField(blank=True, help_text="External link URL")
    document = models.FileField(
        upload_to="course_documents/", null=True, blank=True,
        help_text="Uploaded document for document type",
    )

    # Activity placeholder (linked to Phase 3 Assessment Engine)
    activity_reference = models.CharField(
        max_length=255, blank=True,
        help_text="Placeholder for activity/assessment reference (Phase 3)",
    )

    is_published = models.BooleanField(default=False)
    # Release window (Blackboard parity #16 date-based release)
    release_at = models.DateTimeField(null=True, blank=True)
    hide_at = models.DateTimeField(null=True, blank=True)
    # Formative vs summative classification (Blackboard parity #37)
    is_formative = models.BooleanField(
        default=False,
        help_text="True if this item is formative (practice) rather than graded summative work.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["module", "order"]

    def __str__(self):
        return f"{self.module}: {self.title} ({self.get_content_type_display()})"


# ---------------------------------------------------------------------------
# Course Version States
# ---------------------------------------------------------------------------

class CourseVersion(models.Model):
    """
    Version history for courses. Supports draft → review → published → archived
    lifecycle. Each version is immutable once published.
    """

    STATE_CHOICES = [
        ("draft", "Draft"),
        ("review", "Under Review"),
        ("published", "Published"),
        ("archived", "Archived"),
    ]

    course = models.ForeignKey(
        Course, on_delete=models.CASCADE, related_name="versions"
    )
    version_number = models.PositiveSmallIntegerField()
    state = models.CharField(max_length=20, choices=STATE_CHOICES, default="draft")

    # Snapshot of course content at version time
    snapshot = models.JSONField(
        help_text="JSON snapshot of course structure at this version",
        default=dict,
    )

    created_by = models.ForeignKey(
        "accounts.CustomUser", on_delete=models.SET_NULL, null=True,
        related_name="course_versions_created",
    )
    reviewed_by = models.ForeignKey(
        "accounts.CustomUser", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="course_versions_reviewed",
    )
    review_notes = models.TextField(blank=True)

    published_at = models.DateTimeField(null=True, blank=True)
    archived_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [("course", "version_number")]
        ordering = ["course", "-version_number"]

    def __str__(self):
        return f"{self.course.code} v{self.version_number} ({self.state})"

    def transition(self, new_state: str, actor, notes: str = ""):
        """State machine for version lifecycle."""
        valid_transitions = {
            "draft": ["review"],
            "review": ["draft", "published"],
            "published": ["archived"],
            "archived": [],
        }
        allowed = valid_transitions.get(self.state, [])
        if new_state not in allowed:
            raise ValidationError(
                f"Cannot transition from '{self.state}' to '{new_state}'. "
                f"Allowed: {allowed}"
            )

        from django.utils import timezone

        self.state = new_state
        if new_state == "published":
            self.published_at = timezone.now()
        elif new_state == "archived":
            self.archived_at = timezone.now()
        elif new_state == "review":
            self.reviewed_by = actor
            self.review_notes = notes

        self.save()
