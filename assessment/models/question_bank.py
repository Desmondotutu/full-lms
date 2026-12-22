"""
TG-3.1: Versioned Question Bank

Question entities with versioning, categories/taxonomy, multiple question types,
randomization policies, and immutable attempt snapshots.

Institution-scoped at the data level (course/institution FKs), inside the
single 'public' schema.
"""
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

# ---------------------------------------------------------------------------
# Question Category (hierarchical taxonomy)
# ---------------------------------------------------------------------------

class QuestionCategory(models.Model):
    """Hierarchical category tree for organizing questions (e.g., Math > Algebra > Quadratics)."""

    name = models.CharField(max_length=255)
    code = models.CharField(max_length=50, help_text="Unique slug-like code within parent scope.")
    parent = models.ForeignKey(
        "self", on_delete=models.CASCADE, null=True, blank=True,
        related_name="children",
    )
    description = models.TextField(blank=True)
    # Phase 1: context-scoped bank categories.  Existing rows keep these
    # defaults and behave as before.
    CONTEXT_CHOICES = [
        ("system", "System"),
        ("institution", "Institution"),
        ("category", "Category"),
        ("course", "Course"),
        ("offering", "Offering"),
        ("activity", "Activity"),
    ]
    context_type = models.CharField(
        max_length=20, choices=CONTEXT_CHOICES, default="system",
    )
    context_id = models.PositiveIntegerField(null=True, blank=True)
    sharing = models.BooleanField(default=False)
    sort_order = models.PositiveSmallIntegerField(default=0)

    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("parent", "code")]
        ordering = ["sort_order", "name"]
        verbose_name_plural = "Question categories"

    def __str__(self):
        path = [self.name]
        node = self.parent
        while node:
            path.insert(0, node.name)
            node = node.parent
        return " > ".join(path)

    @property
    def full_path(self) -> str:
        return str(self)


# ---------------------------------------------------------------------------
# Question
# ---------------------------------------------------------------------------

class Question(models.Model):
    """
    A question entity with version-controlled content.

    Published questions are immutable — edits create a new version.
    Retired questions are excluded from new assessments but preserved
    in historical snapshots.
    """

    QUESTION_TYPES = [
        ("mcq_single", "Multiple Choice — Single Select"),
        ("mcq_multi", "Multiple Choice — Multi Select"),
        ("true_false", "True / False"),
        ("fill_blank", "Fill in the Blank"),
        ("essay", "Essay / Open-Ended"),
        ("passage_based", "Passage-Based (Reading Comprehension)"),
        ("ordering", "Ordering / Sequencing"),
        ("matching", "Matching / Pair Association"),
        # Sprint 27 — aviation question types (Blackboard mapping rows
        # #11–13). Answer shape mirrors mcq_single
        # ("selected_option_id"), so they auto-grade through the same
        # engine; the scenario sits in the stem and each option may
        # carry a "regulation_ref" the explanation cites.
        ("flight_scenario", "Flight Scenario"),
        ("simulator_scenario", "Simulator Scenario"),
        ("regulatory_interpretation", "Regulatory Interpretation"),
        # P2 — Blackboard parity types (audit E4/E5). Content/key/answer
        # shapes live in assessment/services/question_types.py.
        ("calculated_formula", "Calculated Formula"),
        ("calculated_numeric", "Calculated Numeric"),
        ("hotspot", "Hotspot"),
        ("jumbled_sentence", "Jumbled Sentence"),
        # Phase 1: information item (content only, no answer/grading).
        ("informationitem", "Information item"),
    ]

    STATUS_CHOICES = [
        ("draft", "Draft"),
        ("review", "Under Review"),
        ("published", "Published"),
        ("retired", "Retired"),
    ]

    DIFFICULTY_CHOICES = [
        ("beginner", "Beginner"),
        ("elementary", "Elementary"),
        ("intermediate", "Intermediate"),
        ("upper_intermediate", "Upper Intermediate"),
        ("advanced", "Advanced"),
        ("expert", "Expert"),
    ]

    title = models.CharField(max_length=500, help_text="Brief internal label for the question.")
    # 32: fits the longest choice value ('regulatory_interpretation',
    # 25) — widening from 20 when the Sprint 27 aviation types landed.
    question_type = models.CharField(max_length=32, choices=QUESTION_TYPES)
    difficulty = models.CharField(max_length=20, choices=DIFFICULTY_CHOICES, default="intermediate")

    # Categorization
    categories = models.ManyToManyField(
        QuestionCategory, blank=True, related_name="questions",
    )

    # Language support
    language = models.CharField(
        max_length=10, default="en",
        help_text="ISO 639-1 language code, e.g. 'en', 'fr', 'es'.",
    )

    # Versioning
    current_version_number = models.PositiveIntegerField(default=1)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="draft")

    # Ownership
    owner = models.ForeignKey(
        "accounts.CustomUser", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="questions_owned",
    )

    # Statistics (denormalized, updated periodically)
    times_used = models.PositiveIntegerField(default=0)
    average_score_pct = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]
        indexes = [
            models.Index(fields=["question_type", "status"]),
            models.Index(fields=["difficulty"]),
            models.Index(fields=["language", "status"]),
        ]

    def __str__(self):
        return f"[{self.get_question_type_display()}] {self.title} (v{self.current_version_number})"

    def publish(self, published_by):
        """Publish the current draft (creates or promotes a version)."""
        if self.status not in ("draft", "review"):
            raise ValidationError(f"Cannot publish question in '{self.status}' state.")
        self.status = "published"
        self.save()

    def retire(self, retired_by):
        """Retire the question — excluded from new assessments but kept in history."""
        self.status = "retired"
        self.save()

    def new_version(self):
        """Increment version number and reset to draft for editing."""
        self.current_version_number += 1
        self.status = "draft"
        self.save()


# ---------------------------------------------------------------------------
# Question Version (immutable content snapshot)
# ---------------------------------------------------------------------------

class QuestionVersion(models.Model):
    """
    Immutable snapshot of a question's content at a specific version.

    When a question is published, a QuestionVersion is frozen. Attempts
    reference this version to ensure consistency regardless of later edits.
    """

    question = models.ForeignKey(
        Question, on_delete=models.CASCADE, related_name="versions",
    )
    # Phase 1 bank entry link.  Nullable to preserve legacy versions.
    bank_entry = models.ForeignKey(
        "assessment.QuestionBankEntry", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="versions",
    )
    VERSION_STATUS_CHOICES = [
        ("draft", "Draft"),
        ("ready", "Ready"),
        ("hidden", "Hidden"),
    ]
    status = models.CharField(
        max_length=20, choices=VERSION_STATUS_CHOICES, default="ready",
    )
    version_number = models.PositiveIntegerField()

    # Content (stored as JSON for flexibility across question types)
    # Structure varies by question_type:
    #   mcq_single/mcq_multi: {stem, options: [{id, text, is_correct}], explanation}
    #   true_false: {stem, is_true, explanation}
    #   fill_blank: {stem_with_blanks, acceptable_answers: [{text, is_exact}], case_sensitive}
    #   essay: {prompt, word_limit, suggested_answer, rubric_id}
    #   passage_based: {passage, sub_questions: [...]}
    #   ordering: {stem, items: [{id, text, correct_position}]}
    #   matching: {stem, pairs: [{left, right}]}
    #   calculated_formula: {stem with [var], variables, formula, unit?}
    #   calculated_numeric: {stem, unit?} (answer/tolerance in the key)
    #   hotspot: {stem, image_url, image_file_key?, regions: [...]}
    #   jumbled_sentence: {stem with [blank], blanks: [{name, options}]}
    content = models.JSONField()

    # Phase 1 question-engine fields (optional; legacy rows keep defaults).
    default_mark = models.DecimalField(
        max_digits=7, decimal_places=2, null=True, blank=True,
    )
    penalty = models.DecimalField(max_digits=7, decimal_places=5, default=0)
    general_feedback = models.TextField(blank=True, default="")
    general_feedback_format = models.CharField(max_length=20, default="html")
    combined_feedback = models.JSONField(default=dict, blank=True)

    # Scoring config
    points = models.DecimalField(max_digits=7, decimal_places=2, default=1)
    partial_credit = models.BooleanField(
        default=False,
        help_text="Allow partial credit (e.g., multi-select MCQ).",
    )
    negative_marking = models.BooleanField(
        default=False,
        help_text="Deduct points for incorrect answers.",
    )
    negative_marking_penalty = models.DecimalField(
        max_digits=5, decimal_places=2, default=0,
        help_text="Points deducted for wrong answer.",
    )

    # Audit
    published_by = models.ForeignKey(
        "accounts.CustomUser", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="question_versions_published",
    )
    published_at = models.DateTimeField(default=timezone.now)
    change_summary = models.CharField(max_length=500, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [("question", "version_number")]
        ordering = ["-version_number"]

    def __str__(self):
        return f"Q#{self.question_id} v{self.version_number}"


# ---------------------------------------------------------------------------
# Question Media
# ---------------------------------------------------------------------------

class QuestionMedia(models.Model):
    """Media attachments for question stems or options (images, audio clips, diagrams)."""

    MEDIA_TYPES = [
        ("image", "Image"),
        ("audio", "Audio Clip"),
        ("video", "Video"),
        ("diagram", "Diagram / Chart"),
        ("document", "Document"),
    ]

    question = models.ForeignKey(
        Question, on_delete=models.CASCADE, related_name="media",
    )
    media_type = models.CharField(max_length=20, choices=MEDIA_TYPES)
    file_key = models.CharField(
        max_length=500, help_text="S3 object key for the media file.",
    )
    original_filename = models.CharField(max_length=500)
    alt_text = models.CharField(max_length=500, blank=True, help_text="Accessibility description.")
    sort_order = models.PositiveSmallIntegerField(default=0)

    uploaded_by = models.ForeignKey(
        "accounts.CustomUser", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="question_media_uploaded",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["question", "sort_order"]
        verbose_name_plural = "Question media"
