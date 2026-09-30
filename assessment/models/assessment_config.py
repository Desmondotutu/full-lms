"""
TG-3.2: Assessment Configuration

Assessment definitions with sections, question assignments, timing, navigation rules,
attempt rules, and accessibility accommodations.
"""
from django.db import models
from django.core.exceptions import ValidationError
from django.utils import timezone


# ---------------------------------------------------------------------------
# Assessment Definition
# ---------------------------------------------------------------------------

class Assessment(models.Model):
    """
    An assessment (quiz, exam, test) linked to a course offering.

    Supports configurable sections, timing, navigation rules, and attempt limits.
    """

    NAVIGATION_CHOICES = [
        ("linear", "Linear — must answer in order"),
        ("free", "Free — navigate any question"),
        ("section_locked", "Section-Locked — free within section, sections sequential"),
    ]

    STATUS_CHOICES = [
        ("draft", "Draft"),
        ("published", "Published"),
        ("closed", "Closed"),
    ]

    course_offering = models.ForeignKey(
        "academic.CourseOffering", on_delete=models.CASCADE,
        related_name="assessments",
    )
    title = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    instructions = models.TextField(
        blank=True,
        help_text="Shown to student before starting the assessment.",
    )

    # Timing (server-authoritative)
    time_limit_minutes = models.PositiveIntegerField(
        null=True, blank=True,
        help_text="Overall time limit. Null = no limit.",
    )
    # Per-section time limits are on AssessmentSection

    # Navigation
    navigation_mode = models.CharField(
        max_length=20, choices=NAVIGATION_CHOICES, default="free",
    )
    allow_backtracking = models.BooleanField(
        default=True,
        help_text="Allow returning to previously answered questions.",
    )

    # Attempt rules
    max_attempts = models.PositiveIntegerField(
        default=1, help_text="Maximum allowed attempts. 0 = unlimited.",
    )
    cooldown_minutes = models.PositiveIntegerField(
        default=0,
        help_text="Minimum minutes between attempts.",
    )
    deadline = models.DateTimeField(
        null=True, blank=True,
        help_text="Hard deadline for all attempts.",
    )

    # Scoring
    total_points = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    passing_score_pct = models.DecimalField(
        max_digits=5, decimal_places=2, default=60,
        help_text="Minimum percentage to pass.",
    )
    show_results_after = models.BooleanField(
        default=True,
        help_text="Show results to student after submission.",
    )
    show_correct_answers = models.BooleanField(
        default=False,
        help_text="Show correct answers after assessment closes.",
    )

    # Shuffling
    shuffle_questions = models.BooleanField(default=False)
    shuffle_options = models.BooleanField(default=True)

    # Access code (Blackboard parity row #29): students must supply this to start
    access_code = models.CharField(
        max_length=32, blank=True,
        help_text="Optional. Students must enter this code to start an attempt.",
    )

    # Grading anonymity (rows #30/#31)
    ANONYMOUS_CHOICES = [
        ("none", "Not anonymous"),
        ("blind", "Anonymous — graders cannot see student identity"),
        ("double", "Parallel — two independent graders per submission"),
    ]
    anonymous_grading = models.CharField(
        max_length=10, choices=ANONYMOUS_CHOICES, default="none",
        help_text="Blind hides student identity from graders; parallel adds "
                  "double-marking with discrepancy flagging (ManualMarking).",
    )

    # Peer review (row #32)
    peer_review_enabled = models.BooleanField(
        default=False,
        help_text="Distribute submitted attempts among students for review.",
    )
    peer_review_count = models.PositiveSmallIntegerField(
        default=3,
        help_text="How many classmates each student reviews when peer review is enabled.",
    )

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="draft")

    created_by = models.ForeignKey(
        "accounts.CustomUser", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="assessments_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.title} — {self.course_offering}"

    def is_available(self) -> bool:
        """Check if assessment is currently available."""
        if self.status != "published":
            return False
        if self.deadline and timezone.now() > self.deadline:
            return False
        return True


# ---------------------------------------------------------------------------
# Assessment Section
# ---------------------------------------------------------------------------

class AssessmentSection(models.Model):
    """
    A section within an assessment with its own instructions, time limit,
    and question pool.
    """

    assessment = models.ForeignKey(
        Assessment, on_delete=models.CASCADE, related_name="sections",
    )
    title = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    instructions = models.TextField(blank=True)

    order = models.PositiveSmallIntegerField(default=0)

    # Section-specific timing (overrides assessment-level if set)
    time_limit_minutes = models.PositiveIntegerField(null=True, blank=True)

    # Randomization
    randomize_questions = models.BooleanField(
        default=False,
        help_text="Randomize question order within this section.",
    )
    # Pool-based selection: pick N random questions from the pool
    pool_count = models.PositiveIntegerField(
        null=True, blank=True,
        help_text="If set, randomly select this many questions from the assigned pool.",
    )

    # Page breaks (Blackboard parity row #28): each section can render as
    # one or more pages; a positive page_breaks value inserts that many
    # page boundaries between the section's questions.
    page_breaks = models.PositiveSmallIntegerField(
        default=0,
        help_text="Number of page breaks inside this section (0 = single page).",
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["assessment", "order"]

    def __str__(self):
        return f"{self.assessment.title} / {self.title}"


# ---------------------------------------------------------------------------
# Section-Question Assignment (through table)
# ---------------------------------------------------------------------------

class AssessmentSectionQuestion(models.Model):
    """
    Assign a question version to a section with ordering.
    Links to QuestionVersion for immutability.
    """

    section = models.ForeignKey(
        AssessmentSection, on_delete=models.CASCADE, related_name="assigned_questions",
    )
    question_version = models.ForeignKey(
        "QuestionVersion", on_delete=models.CASCADE, related_name="section_assignments",
    )
    order = models.PositiveSmallIntegerField(default=0)
    # Override points per question in this specific assignment
    override_points = models.DecimalField(
        max_digits=7, decimal_places=2, null=True, blank=True,
        help_text="Override the question version's default points for this assessment.",
    )

    class Meta:
        ordering = ["section", "order"]
        unique_together = [("section", "question_version")]

    def __str__(self):
        return f"Section {self.section_id} / Q#{self.question_version_id}"

    @property
    def effective_points(self):
        return self.override_points or self.question_version.points


# ---------------------------------------------------------------------------
# Accessibility Accommodations
# ---------------------------------------------------------------------------

class AssessmentAccommodation(models.Model):
    """
    Per-student accommodations for an assessment.
    Applied server-side — client clock manipulation is impossible.
    """

    ACCOMMODATION_TYPES = [
        ("extra_time_pct", "Extra Time (%)"),
        ("extra_time_fixed", "Extra Time (Fixed Minutes)"),
        ("separate_room", "Separate Room"),
        ("screen_reader", "Screen Reader Mode"),
        ("large_print", "Large Print"),
        ("color_blind", "Color-Blind Friendly Palette"),
        ("custom", "Custom"),
    ]

    assessment = models.ForeignKey(
        Assessment, on_delete=models.CASCADE, related_name="accommodations",
    )
    student = models.ForeignKey(
        "accounts.CustomUser", on_delete=models.CASCADE, related_name="assessment_accommodations",
    )
    accommodation_type = models.CharField(max_length=30, choices=ACCOMMODATION_TYPES)
    value = models.CharField(
        max_length=50, blank=True,
        help_text="e.g., '50' for 50% extra time, or free-text for custom.",
    )
    reason = models.TextField(blank=True)

    approved_by = models.ForeignKey(
        "accounts.CustomUser", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="accommodations_approved",
    )
    approved_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [("assessment", "student", "accommodation_type")]
        ordering = ["assessment", "student"]

    def __str__(self):
        return f"{self.student} — {self.get_accommodation_type_display()} for {self.assessment.title}"

    def effective_time_limit(self, base_minutes: int | None) -> int | None:
        """Calculate the student's actual time limit with accommodation applied."""
        if base_minutes is None:
            return None
        if self.accommodation_type == "extra_time_pct":
            pct = float(self.value or 0)
            return int(base_minutes * (1 + pct / 100))
        if self.accommodation_type == "extra_time_fixed":
            extra = int(self.value or 0)
            return base_minutes + extra
        return base_minutes
