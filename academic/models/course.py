"""
TG-2.2: Course Catalog models

Course master records, prerequisites, course offerings per term,
instructor assignment, and course builder (modules/content).
"""
import re

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models

#: A course theme colour is exactly ``#RRGGBB`` (P3 H6b). Shared by the
#: model field and the API serializer so the two cannot drift.
THEME_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
theme_color_validator = RegexValidator(
    THEME_COLOR_RE, message="Theme colour must be a hex colour like #003366.",
)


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

    # Training programme this course belongs to (Phase 4 sprint 30).
    program = models.ForeignKey(
        "academic.Program", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="courses",
        help_text="Training programme this course belongs to. Every course belongs to exactly one programme.",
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

    # Moodle-style course format (Phase 0): topics / weeks / single activity.
    FORMAT_CHOICES = [
        ("topics", "Topics / custom sections"),
        ("weeks", "Weekly sections"),
        ("singleactivity", "Single activity"),
    ]
    format = models.CharField(
        max_length=20, choices=FORMAT_CHOICES, default="topics",
    )

    is_active = models.BooleanField(default=True)
    # Course-level progress-tracking switch (B12): when off, learners see no
    # mark-complete controls or progress bars anywhere in the course, even
    # if individual learning modules enable tracking. Default on preserves
    # the pre-existing student experience.
    progress_tracking_enabled = models.BooleanField(
        default=True,
        help_text="Master switch for learner progress tracking in this course.",
    )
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
        limit_choices_to={"role__in": ["instructor", "institution_admin"]},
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

    # Course theme (P3 H6b, Blackboard course themes). Lives on the
    # OFFERING, beside banner_image/course_image and the rest of Display
    # Settings: the banner a learner sees is a property of the section they
    # enrolled in, so two sections/terms of one course may be themed
    # differently and the Display Settings panel stays offering-scoped.
    theme_color = models.CharField(
        max_length=7, blank=True, default="",
        validators=[theme_color_validator],
        help_text="Per-course theme colour as #RRGGBB. Blank = platform brand colour.",
    )
    BANNER_STYLE_CHOICES = [
        ("gradient", "Theme gradient (banner image when set)"),
        ("solid", "Solid theme colour"),
        ("image", "Banner image only"),
    ]
    banner_style = models.CharField(
        max_length=20, choices=BANNER_STYLE_CHOICES, default="gradient",
        help_text="How the course header/banner area is painted.",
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

    # Accommodations & overall grade (Phase 4 sprint 29)
    accommodation_extra_time_minutes = models.PositiveIntegerField(
        default=0,
        help_text="Extra time granted on every timed assessment, in minutes.",
    )
    accommodation_no_late_penalty = models.BooleanField(
        default=False,
        help_text="True disables late penalties for every assessment in this course.",
    )
    overall_grade_mode = models.CharField(
        max_length=20,
        choices=[
            ("weighted", "Weighted percentage"),
            ("points", "Cumulative points"),
            ("advanced", "Advanced formula"),
        ],
        default="weighted",
        help_text="How the Overall Grade is computed for this course.",
    )
    # Advanced Formula mode (E11): formula over category/item/calculation
    # totals, e.g. "[Homework] * 0.4 + [Final] * 0.6" where each reference
    # is a ratio (0-1) and the result is read as a ratio. Validated on
    # save (clean()) — unknown references are rejected.
    overall_grade_formula = models.TextField(
        blank=True, default="",
        help_text="Advanced-formula overall grade, e.g. "
                  "'[Homework] * 0.4 + [Final] * 0.6'.",
    )
    show_overall_grade_to_students = models.BooleanField(
        default=False,
        help_text="Whether students may see their Overall Grade (set up before viewing).",
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("course", "term", "section")]
        ordering = ["term", "course__code", "section"]

    def __str__(self):
        return f"{self.course.code}-{self.section} ({self.term.code})"

    def clean(self):
        super().clean()
        if self.overall_grade_mode == "advanced":
            from django.core.exceptions import ValidationError

            if not (self.overall_grade_formula or "").strip():
                raise ValidationError({
                    "overall_grade_formula":
                        "Advanced formula mode needs a formula.",
                })
            if self.pk:
                # Validate references against this offering's items,
                # categories and calculation columns; unknown refs are
                # rejected rather than silently counting as 0.
                from academic.services.gradebook_service import (
                    validate_overall_formula,
                )
                try:
                    validate_overall_formula(self, self.overall_grade_formula)
                except ValidationError as exc:
                    raise ValidationError(
                        {"overall_grade_formula": exc.messages}
                    )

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
    Folders nest via ``parent`` up to the Blackboard Ultra maximum depth
    (``MAX_DEPTH`` ancestors; root module = depth 0, so Module > Folder >
    Folder > Folder > Folder is the deepest legal chain).
    """

    MAX_DEPTH = 4

    course = models.ForeignKey(
        Course, on_delete=models.CASCADE, related_name="modules"
    )
    parent = models.ForeignKey(
        "self", on_delete=models.CASCADE, null=True, blank=True,
        related_name="children",
        help_text="Parent folder module. Null for a top-level module.",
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

    # Ultra Course View container type (§2.4.1)
    CONTAINER_TYPE_CHOICES = [
        ("folder", "Folder"),
        ("learning_module", "Learning Module"),
    ]
    container_type = models.CharField(
        max_length=20, choices=CONTAINER_TYPE_CHOICES, default="learning_module",
        help_text="Folder (no progress/sequence) or Learning Module (progress + optional forced sequence).",
    )
    thumbnail = models.ImageField(
        upload_to="module_thumbnails/", null=True, blank=True,
        help_text="Thumbnail shown for Learning Modules.",
    )
    forced_sequence = models.BooleanField(
        default=False,
        help_text="Learning Module only: items must be completed in order.",
    )
    progress_tracking_enabled = models.BooleanField(
        default=False,
        help_text="Learning Module only: track per-item progress for students.",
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

    def save(self, *args, **kwargs):
        if self.parent is not None:
            # Validate on create / reparent only: a legacy chain deeper than
            # MAX_DEPTH must stay editable (title fixes) even though it can
            # no longer be extended or moved deeper.
            parent_changed = True
            if self.pk:
                parent_changed = (
                    CourseModule.objects.filter(pk=self.pk)
                    .values_list("parent_id", flat=True).first()
                    != self.parent_id
                )
            if parent_changed:
                self.validate_parent(self.parent)
        super().save(*args, **kwargs)

    def subtree_height(self) -> int:
        """Deepest descendant distance below this module (leaf = 0)."""
        children = list(self.children.all()) if self.pk else []
        if not children:
            return 0
        return 1 + max(child.subtree_height() for child in children)

    def depth(self) -> int:
        """Number of ancestors (root = 0). Unbounded."""
        level = 0
        current = self.parent
        seen = {self.pk}
        while current is not None:
            if current.pk in seen:
                # Guard against a corrupt cycle in stored data.
                break
            seen.add(current.pk)
            level += 1
            current = current.parent
        return level

    def would_create_cycle(self, parent) -> bool:
        """True if setting ``self.parent = parent`` would close a cycle."""
        if parent is None:
            return False
        if parent.pk == self.pk:
            return True
        current = parent
        seen = {self.pk}
        while current is not None:
            if current.pk in seen:
                return True
            seen.add(current.pk)
            current = current.parent
        return False

    def validate_parent(self, parent=None):
        """Validate a (proposed) parent. Defaults to ``self.parent``.

        Raises ``django.core.exceptions.ValidationError`` on self-parent,
        cycle, or cross-course parent.
        """
        from django.core.exceptions import ValidationError

        target = self.parent if parent is None else parent
        if target is None:
            return
        if target.pk == self.pk:
            raise ValidationError("A module cannot be its own parent.")
        if self.would_create_cycle(target):
            raise ValidationError("Setting this parent would create a folder cycle.")
        if target.course_id != self.course_id:
            raise ValidationError("A parent module must belong to the same course.")

        # Blackboard Ultra nesting cap: depth (ancestors, root = 0) may not
        # exceed MAX_DEPTH. The proposed depth counts the new parent's own
        # depth plus this module's whole subtree, so reparenting a tree
        # cannot smuggle its leaves past the cap.
        proposed_depth = target.depth() + 1 + self.subtree_height()
        if proposed_depth > self.MAX_DEPTH:
            raise ValidationError(
                f"Folders may nest at most {self.MAX_DEPTH} levels deep "
                f"(this move would reach depth {proposed_depth})."
            )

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
        # C12: a placeable AI Conversation (Blackboard parity). ``body``
        # carries the instructor's focus/prompt for the conversation;
        # student threads are ai.TutorConversation rows linked back here.
        ("ai_conversation", "AI Conversation"),
        ("ultra_document", "Document (blocks)"),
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

    # Provenance for externally-sourced items (cloud-storage picker,
    # mashup embeds): e.g. source_provider="google_drive"/"youtube".
    source_provider = models.CharField(max_length=40, blank=True, default="")
    source_mime_type = models.CharField(max_length=120, blank=True, default="")

    # LOR link (B14): when set, this item renders live from the learning
    # object, so repository edits reflect here. A copy insert leaves it null
    # and materialises its own blocks/body instead.
    learning_object = models.ForeignKey(
        "academic.LearningObject", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="linked_items",
    )
    # Content Collection provenance (B13) for items inserted from the library.
    source_collection_file = models.ForeignKey(
        "academic.ContentCollectionFile", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="inserted_items",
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
# Block-Based Document Editing
# ---------------------------------------------------------------------------

class ContentBlock(models.Model):
    """
    Block within a document/content item for block-based editing.
    Supports text, HTML, knowledge checks, file uploads, cloud uploads, images, and dividers.
    """

    BLOCK_TYPE_CHOICES = [
        ("text", "Text Editor"),
        ("html", "HTML"),
        ("knowledge-check", "Knowledge Check"),
        ("file-upload", "File Upload"),
        ("cloud-upload", "Cloud Upload"),
        ("image", "Image"),
        ("divider", "Divider"),
        ("link", "Link"),
    ]

    content_item = models.ForeignKey(
        ContentItem, on_delete=models.CASCADE, related_name="blocks"
    )
    block_type = models.CharField(max_length=20, choices=BLOCK_TYPE_CHOICES)
    order = models.PositiveSmallIntegerField(default=0)
    content_json = models.JSONField(
        help_text="JSON content specific to block type (e.g., question text, file metadata)",
        default=dict,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["content_item", "order"]

    def __str__(self):
        return f"{self.block_type} block in {self.content_item.title}"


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


# ---------------------------------------------------------------------------
# Knowledge Check attempts (C14)
# ---------------------------------------------------------------------------

class KnowledgeCheckAttempt(models.Model):
    """One learner submission against a knowledge-check block.

    Completion = every question answered correctly in a single attempt;
    learners may retry, and every attempt is kept so instructors see both
    attempt volume and distinct completers.
    """

    block = models.ForeignKey(
        ContentBlock, on_delete=models.CASCADE, related_name="kc_attempts",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name="knowledge_check_attempts",
    )
    # {question_id: selected_option_index}
    answers = models.JSONField(default=dict)
    score = models.PositiveSmallIntegerField(default=0)
    total = models.PositiveSmallIntegerField(default=0)
    completed = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["block", "user"])]

    def __str__(self):
        return f"KC attempt by {self.user} on block {self.block_id}: {self.score}/{self.total}"


# ---------------------------------------------------------------------------
# Learning Object Repository (B14) + Content Collection (B13)
# ---------------------------------------------------------------------------

class LearningObject(models.Model):
    """A reusable learning object in the repository.

    Payload is any combination of block document (``blocks`` JSON, same shape
    as ContentBlock.content_json entries), rich-text ``body``, an uploaded
    ``file`` and/or an ``external_url``. Inserting into a course either
    copies the payload into a new ContentItem or links the item to this
    object so later edits (each bumping ``version``) reflect in the course.
    """

    VISIBILITY_CHOICES = [
        ("private", "Private (owner only)"),
        ("institution", "Institution"),
        ("public", "Public"),
    ]

    title = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    body = models.TextField(blank=True, help_text="Rich-text HTML payload")
    blocks = models.JSONField(
        default=list, blank=True,
        help_text="[{block_type, content_json}] document payload",
    )
    external_url = models.URLField(blank=True)
    file = models.FileField(upload_to="learning_objects/", null=True, blank=True)
    version = models.PositiveIntegerField(default=1)
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name="learning_objects",
    )
    institution = models.ForeignKey(
        "academic.Institution", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="learning_objects",
    )
    tags = models.JSONField(default=list, blank=True)
    visibility = models.CharField(
        max_length=20, choices=VISIBILITY_CHOICES, default="institution",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]

    def __str__(self):
        return f"{self.title} (v{self.version})"


class ContentCollectionFile(models.Model):
    """One file in a course's Content Collection library (B13).

    ``folder`` is a slash path (e.g. "Week 1/Slides"); empty = collection
    root. Inserting a file into content creates a document ContentItem that
    shares the stored file and records provenance via
    ``ContentItem.source_collection_file``.
    """

    course = models.ForeignKey(
        Course, on_delete=models.CASCADE, related_name="collection_files",
    )
    file = models.FileField(upload_to="content_collection/")
    original_name = models.CharField(max_length=255)
    folder = models.CharField(max_length=255, blank=True, default="")
    tags = models.JSONField(default=list, blank=True)
    size_bytes = models.PositiveBigIntegerField(default=0)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
        related_name="collection_uploads",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["folder", "original_name"]

    def __str__(self):
        return f"{self.course.code} collection: {self.folder}/{self.original_name}"
