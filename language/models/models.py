"""
Language test models — test definitions, skill sections, score conversion,
CEFR mapping, and result reporting.
"""

from decimal import Decimal

from django.db import models
from django.utils import timezone

# ---------------------------------------------------------------------------
# Language Test Definition
# ---------------------------------------------------------------------------


class LanguageTest(models.Model):
    """
    A language proficiency test definition linked to a course offering.

    Supports placement, progress, mock, and diagnostic test types with
    configurable sections (reading, writing, listening, speaking, grammar,
    vocabulary), weights, and CEFR score mapping.
    """

    TEST_TYPE_CHOICES = [
        ("placement", "Placement"),
        ("progress", "Progress"),
        ("mock", "Mock Exam"),
        ("diagnostic", "Diagnostic"),
    ]

    LANGUAGE_CHOICES = [
        ("en", "English"),
        ("fr", "French"),
        ("de", "German"),
        ("es", "Spanish"),
        ("it", "Italian"),
        ("pt", "Portuguese"),
        ("zh", "Chinese"),
        ("ja", "Japanese"),
        ("ko", "Korean"),
        ("ar", "Arabic"),
        ("ru", "Russian"),
    ]

    course_offering = models.ForeignKey(
        "academic.CourseOffering",
        on_delete=models.CASCADE,
        related_name="language_tests",
    )
    title = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    test_type = models.CharField(max_length=20, choices=TEST_TYPE_CHOICES, default="progress")
    language = models.CharField(max_length=5, choices=LANGUAGE_CHOICES, default="en")
    target_level = models.CharField(
        max_length=3,
        help_text="Target CEFR level for this test (A1, A2, B1, B2, C1, C2).",
    )

    total_max_score = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal("100.00"))
    passing_score_pct = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal("60.00")
    )

    # Linked to assessment for the question engine
    assessment = models.ForeignKey(
        "assessment.Assessment",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="language_tests",
        help_text="Optional link to an Assessment for question delivery.",
    )

    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="language_tests_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.title} ({self.get_language_display()}, {self.get_test_type_display()})"


# ---------------------------------------------------------------------------
# Language Test Section
# ---------------------------------------------------------------------------


class LanguageTestSection(models.Model):
    """
    A skill section within a language test.

    Each section targets a language skill (reading, writing, listening,
    speaking, grammar, vocabulary) with its own weight, instructions, and
    media attachments.
    """

    SKILL_CHOICES = [
        ("reading", "Reading"),
        ("writing", "Writing"),
        ("listening", "Listening"),
        ("speaking", "Speaking"),
        ("grammar", "Grammar"),
        ("vocabulary", "Vocabulary"),
    ]

    language_test = models.ForeignKey(
        LanguageTest,
        on_delete=models.CASCADE,
        related_name="sections",
    )
    title = models.CharField(max_length=255)
    skill = models.CharField(max_length=20, choices=SKILL_CHOICES)
    description = models.TextField(blank=True)

    # Instructions (text, audio, video)
    instructions_text = models.TextField(blank=True)
    instructions_audio_url = models.URLField(blank=True)
    instructions_video_url = models.URLField(blank=True)

    # Weight in the overall test (all sections sum to 1.0)
    weight = models.DecimalField(
        max_digits=5,
        decimal_places=4,
        default=Decimal("0.2500"),
        help_text="Relative weight of this section (all sections should sum to 1.0).",
    )
    max_score = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal("25.00"))

    order = models.PositiveSmallIntegerField(default=0)

    # Optional: link to an assessment section for question groups
    assessment_section = models.ForeignKey(
        "assessment.AssessmentSection",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="language_sections",
    )

    # Media attachments for section instructions
    media = models.JSONField(
        default=list,
        blank=True,
        help_text="List of media attachments for this section's instructions.",
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["language_test", "order"]

    def __str__(self):
        return f"{self.language_test.title} / {self.title} ({self.get_skill_display()})"


# ---------------------------------------------------------------------------
# CEFR Level Mapping
# ---------------------------------------------------------------------------


class CEFRMapping(models.Model):
    """
    Maps raw/section scores to CEFR levels (A1–C2) with evidence annotation.

    Each mapping is versioned — changes create a new version rather than
    mutating existing results.
    """

    CEFR_LEVELS = [
        ("A1", "A1 — Beginner"),
        ("A2", "A2 — Elementary"),
        ("B1", "B1 — Intermediate"),
        ("B2", "B2 — Upper Intermediate"),
        ("C1", "C1 — Advanced"),
        ("C2", "C2 — Proficient"),
    ]

    EVIDENCE_LEVELS = [
        ("official", "Official Table — Mapped from standardized conversion table"),
        ("advisory", "Advisory Estimate — Based on internal calibration"),
        ("experimental", "Experimental — Not yet validated"),
    ]

    language_test = models.ForeignKey(
        LanguageTest,
        on_delete=models.CASCADE,
        related_name="cefr_mappings",
    )
    cefr_level = models.CharField(max_length=3, choices=CEFR_LEVELS)
    evidence_level = models.CharField(
        max_length=20,
        choices=EVIDENCE_LEVELS,
        default="advisory",
    )

    # Score thresholds
    min_score_pct = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        help_text="Minimum percentage score for this CEFR level.",
    )
    max_score_pct = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        help_text="Maximum percentage score for this CEFR level.",
    )

    # Per-skill thresholds (JSON: skill → min score required)
    skill_thresholds = models.JSONField(
        default=dict,
        blank=True,
        help_text="Per-skill minimum scores required for this level, "
        "e.g., {'reading': 60, 'writing': 55}.",
    )

    # Description of what this level means for this test
    level_description = models.TextField(
        blank=True,
        help_text="CEFR-aligned descriptor for this level in the context of this test.",
    )

    version = models.PositiveIntegerField(default=1)
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="cefr_mappings_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["language_test", "min_score_pct"]
        unique_together = [("language_test", "cefr_level", "version")]

    def __str__(self):
        return (
            f"{self.language_test.title} → {self.cefr_level} ({self.get_evidence_level_display()})"
        )


# ---------------------------------------------------------------------------
# Score Conversion Table
# ---------------------------------------------------------------------------


class ScoreConversionTable(models.Model):
    """
    Configurable raw-score → scaled-score conversion per test.

    Tables are versioned — changes create audit events and never retroactively
    modify published results.
    """

    language_test = models.ForeignKey(
        LanguageTest,
        on_delete=models.CASCADE,
        related_name="score_conversions",
    )

    # The conversion mapping: raw score ranges → scaled score
    # e.g., [{"raw_min": 0, "raw_max": 10, "scaled": 0}, {"raw_min": 11, "raw_max": 20, "scaled": 5}]
    conversion_table = models.JSONField(
        help_text="List of conversion entries mapping raw score ranges to scaled scores.",
    )

    # Optional: per-skill conversion overrides
    skill_overrides = models.JSONField(
        default=dict,
        blank=True,
        help_text="Per-skill conversion overrides, e.g., {'reading': [...], 'listening': [...]}.",
    )

    version = models.PositiveIntegerField(default=1)
    is_active = models.BooleanField(default=True)

    notes = models.TextField(blank=True)
    approved_by = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="score_conversions_approved",
    )
    approved_at = models.DateTimeField(null=True, blank=True)

    created_by = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="score_conversions_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-version"]
        unique_together = [("language_test", "version")]

    def __str__(self):
        return f"Score Conversion v{self.version} for {self.language_test.title}"

    def convert(self, raw_score: Decimal, skill: str | None = None) -> Decimal:
        """Convert a raw score using this table, optionally per-skill."""
        if skill and skill in self.skill_overrides:
            table = self.skill_overrides[skill]
        else:
            table = self.conversion_table

        for entry in table:
            raw_min = Decimal(str(entry.get("raw_min", 0)))
            raw_max = Decimal(str(entry.get("raw_max", 0)))
            if raw_min <= raw_score <= raw_max:
                return Decimal(str(entry.get("scaled", raw_score)))
        return raw_score


# ---------------------------------------------------------------------------
# Language Test Attempt
# ---------------------------------------------------------------------------


class LanguageTestAttempt(models.Model):
    """
    A student's attempt at a language test, linking to the assessment attempt
    and storing language-specific results.
    """

    language_test = models.ForeignKey(
        LanguageTest,
        on_delete=models.CASCADE,
        related_name="attempts",
    )
    student = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.CASCADE,
        related_name="language_test_attempts",
    )
    assessment_attempt = models.ForeignKey(
        "assessment.AssessmentAttempt",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="language_attempts",
    )

    # Timing
    started_at = models.DateTimeField(default=timezone.now)
    completed_at = models.DateTimeField(null=True, blank=True)

    # Scores
    total_raw_score = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    total_scaled_score = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    total_percentage = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)

    # CEFR result (populated after scoring)
    cefr_level = models.CharField(max_length=3, blank=True)
    cefr_evidence_level = models.CharField(max_length=20, blank=True)

    # Per-skill breakdown
    skill_scores = models.JSONField(
        default=dict,
        blank=True,
        help_text="Per-skill scores: {reading: {raw, scaled, cefr}, writing: {...}, ...}",
    )

    status = models.CharField(
        max_length=20,
        choices=[
            ("in_progress", "In Progress"),
            ("completed", "Completed"),
            ("abandoned", "Abandoned"),
        ],
        default="in_progress",
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("language_test", "student")]
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.student} — {self.language_test.title}"

    def calculate_cefr(self, mapping_qs) -> str | None:
        """Determine CEFR level from percentage score using active mappings."""
        if self.total_percentage is None:
            return None
        for mapping in mapping_qs.order_by("-min_score_pct"):
            if self.total_percentage >= mapping.min_score_pct:
                return mapping.cefr_level
        return None


# ---------------------------------------------------------------------------
# Speaking Audio Recording
# ---------------------------------------------------------------------------


class SpeakingAudioRecording(models.Model):
    """
    A speaking-section audio recording captured via browser MediaRecorder API.

    Supports upload resume, format validation, and playback.
    """

    STATUS_CHOICES = [
        ("uploading", "Uploading"),
        ("processing", "Processing"),
        ("ready", "Ready for Review"),
        ("error", "Error"),
    ]

    attempt = models.ForeignKey(
        LanguageTestAttempt,
        on_delete=models.CASCADE,
        related_name="audio_recordings",
    )
    section = models.ForeignKey(
        LanguageTestSection,
        on_delete=models.CASCADE,
        related_name="audio_recordings",
    )

    # File metadata
    file_key = models.CharField(max_length=512, help_text="Storage key/path for the audio file.")
    original_filename = models.CharField(max_length=255)
    mime_type = models.CharField(max_length=50, default="audio/webm")
    file_size_bytes = models.PositiveBigIntegerField(null=True, blank=True)
    duration_seconds = models.FloatField(null=True, blank=True)

    # Upload progress and resume support
    upload_id = models.CharField(
        max_length=64,
        unique=True,
        null=True,
        blank=True,
        help_text="Resumable upload identifier.",
    )
    upload_progress_bytes = models.PositiveBigIntegerField(default=0)

    # Browser/device info for compatibility matrix
    user_agent = models.TextField(blank=True)
    browser = models.CharField(max_length=50, blank=True)
    browser_version = models.CharField(max_length=20, blank=True)
    os_name = models.CharField(max_length=50, blank=True)
    device_type = models.CharField(max_length=20, blank=True)  # desktop, mobile, tablet

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="uploading")
    error_message = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Audio recording for {self.attempt} — {self.section.title}"


# ---------------------------------------------------------------------------
# Language Test Result Report
# ---------------------------------------------------------------------------


class LanguageTestReport(models.Model):
    """
    A generated result report for a completed language test attempt.

    Includes per-skill breakdown, CEFR mapping, progress comparison, and
    strength/weakness indicators. Can be rendered as PDF or in-app view.
    """

    attempt = models.OneToOneField(
        LanguageTestAttempt,
        on_delete=models.CASCADE,
        related_name="report",
    )
    language_test = models.ForeignKey(
        LanguageTest,
        on_delete=models.CASCADE,
        related_name="reports",
    )

    # CEFR result
    overall_cefr = models.CharField(max_length=3)
    cefr_evidence = models.CharField(max_length=20)
    cefr_description = models.TextField(blank=True)

    # Per-skill breakdown
    skill_results = models.JSONField(
        help_text="Detailed per-skill results with scores, CEFR, and descriptors.",
    )

    # Strength/weakness analysis
    strengths = models.JSONField(
        default=list, help_text="Skills or areas where the student performed well."
    )
    weaknesses = models.JSONField(default=list, help_text="Skills or areas needing improvement.")

    # Progress comparison (requires prior attempt data)
    progress_since_last = models.JSONField(
        default=dict,
        blank=True,
        help_text="Comparison to previous attempt: {total_change_pct, skill_changes: {...}}",
    )

    # Report generation
    generated_at = models.DateTimeField(default=timezone.now)
    generated_by = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="language_reports_generated",
    )

    # PDF export
    pdf_file_key = models.CharField(max_length=512, blank=True)
    pdf_generated_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-generated_at"]

    def __str__(self):
        return f"Report for {self.attempt} — {self.overall_cefr}"
