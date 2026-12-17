"""
TG-3.3: Scoring, Marking, and Appeals

Objective scoring engine (deterministic, golden-tested), manual marking queues
with rubrics, moderation workflow, and appeals.
"""

from django.db import models
from django.utils import timezone

# ---------------------------------------------------------------------------
# Objective Answer Key
# ---------------------------------------------------------------------------


class ObjectiveAnswerKey(models.Model):
    """
    The correct answer(s) for auto-gradable question types.

    Separated from QuestionVersion so answer keys can be stored securely
    and never leaked to the client before assessment close.
    """

    question_version = models.OneToOneField(
        "QuestionVersion",
        on_delete=models.CASCADE,
        related_name="answer_key",
    )

    # The correct answer — structure mirrors AttemptAnswer.answer_data
    correct_answer = models.JSONField()

    # Partial credit rules
    partial_credit_rules = models.JSONField(
        default=dict,
        blank=True,
        help_text="Rules for partial credit allocation, e.g., "
        "{'multi_select': 'proportional'} or {'multi_select': 'all_or_nothing'}.",
    )

    # Explanation (shown after assessment close)
    explanation = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Answer Key for {self.question_version}"


# ---------------------------------------------------------------------------
# Rubric
# ---------------------------------------------------------------------------


class Rubric(models.Model):
    """
    A scoring rubric for manual marking (essays, open-ended questions).

    Rubrics define criteria with descriptors at each level.
    """

    title = models.CharField(max_length=255)
    description = models.TextField(blank=True)

    # Can be shared across assessments or specific to one
    assessment = models.ForeignKey(
        "Assessment",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="rubrics",
    )
    question_version = models.ForeignKey(
        "QuestionVersion",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="rubrics",
    )

    total_max_score = models.DecimalField(max_digits=7, decimal_places=2, default=0)

    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="rubrics_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.title


class RubricCriterion(models.Model):
    """
    A single criterion within a rubric (e.g., "Thesis Statement", "Evidence", "Grammar").
    """

    rubric = models.ForeignKey(
        Rubric,
        on_delete=models.CASCADE,
        related_name="criteria",
    )
    name = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    max_score = models.DecimalField(max_digits=7, decimal_places=2, default=0)
    weight = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=1,
        help_text="Relative weight of this criterion.",
    )
    sort_order = models.PositiveSmallIntegerField(default=0)

    # Level descriptors (stored as JSON for flexibility)
    # e.g., [{"level": 4, "label": "Excellent", "range": "9-10", "description": "..."}]
    levels = models.JSONField(
        default=list,
        blank=True,
        help_text="Performance level descriptors for this criterion.",
    )

    class Meta:
        ordering = ["rubric", "sort_order"]

    def __str__(self):
        return f"{self.rubric.title} / {self.name}"


# ---------------------------------------------------------------------------
# Manual Marking
# ---------------------------------------------------------------------------


class ManualMarking(models.Model):
    """
    A manual grade assigned by an instructor/marker for a single answer.

    Supports blind marking and double-marking with discrepancy flagging.
    """

    attempt_answer = models.ForeignKey(
        "AttemptAnswer",
        on_delete=models.CASCADE,
        related_name="manual_markings",
    )
    marker = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="manual_markings_done",
    )

    # Scoring
    score = models.DecimalField(max_digits=7, decimal_places=2, null=True, blank=True)
    max_score = models.DecimalField(max_digits=7, decimal_places=2, default=1)

    # Rubric-based scoring (criterion → score)
    rubric_scores = models.JSONField(
        default=dict,
        blank=True,
        help_text="Mapping of criterion_id → score.",
    )

    # Marker notes and inline comments
    general_comment = models.TextField(blank=True)
    inline_comments = models.JSONField(
        default=dict,
        blank=True,
        help_text="Position-based comments on the answer text.",
    )

    # Blind marking
    is_blind = models.BooleanField(
        default=False,
        help_text="Marker cannot see student identity.",
    )

    # Double-marking
    is_secondary = models.BooleanField(
        default=False,
        help_text="This is the second marker's evaluation.",
    )
    # If primary and secondary marks differ beyond threshold, flag for moderation
    discrepancy_flagged = models.BooleanField(default=False)
    discrepancy_threshold_pct = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=15,
        help_text="Percentage difference that triggers discrepancy review.",
    )

    marked_at = models.DateTimeField(default=timezone.now)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Manual marking for {self.attempt_answer} by {self.marker}"


# ---------------------------------------------------------------------------
# Manual Marking Queue
# ---------------------------------------------------------------------------


class ManualMarkingQueue(models.Model):
    """
    A queue of answers awaiting manual marking, organized by assessment section.
    """

    STATUS_CHOICES = [
        ("pending", "Pending"),
        ("assigned", "Assigned to Marker"),
        ("in_progress", "In Progress"),
        ("completed", "Completed"),
    ]

    assessment = models.ForeignKey(
        "Assessment",
        on_delete=models.CASCADE,
        related_name="marking_queues",
    )
    section = models.ForeignKey(
        "AssessmentSection",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="marking_queues",
    )
    marker = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="marking_queues_assigned",
    )

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="pending")
    total_items = models.PositiveIntegerField(default=0)
    completed_items = models.PositiveIntegerField(default=0)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Marking Queue: {self.assessment.title} / {self.section.title if self.section else 'All'}"


# ---------------------------------------------------------------------------
# Moderation Action
# ---------------------------------------------------------------------------


class ModerationAction(models.Model):
    """
    A moderation action on a manual marking — approve, return for re-mark,
    or override with a different score.

    QA-GATE-3.4: Every moderation action is audited with actor, timestamp,
    before/after values, and reason.
    """

    ACTION_CHOICES = [
        ("approve", "Approve — Confirm Mark"),
        ("return", "Return for Re-Mark"),
        ("override", "Override — Change Score"),
    ]

    manual_marking = models.ForeignKey(
        ManualMarking,
        on_delete=models.CASCADE,
        related_name="moderation_actions",
    )
    moderator = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.SET_NULL,
        null=True,
        related_name="moderation_actions_taken",
    )
    action = models.CharField(max_length=20, choices=ACTION_CHOICES)
    reason = models.TextField(blank=True)

    # State before/after for audit
    score_before = models.DecimalField(max_digits=7, decimal_places=2, null=True, blank=True)
    score_after = models.DecimalField(max_digits=7, decimal_places=2, null=True, blank=True)

    taken_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-taken_at"]

    def __str__(self):
        return f"Moderation [{self.action}] by {self.moderator} on {self.manual_marking}"


# ---------------------------------------------------------------------------
# Grade Appeal
# ---------------------------------------------------------------------------


class GradeAppeal(models.Model):
    """
    A student's appeal of a grade with full lifecycle tracking.

    Original grade is preserved regardless of outcome.
    """

    STATUS_CHOICES = [
        ("pending", "Pending Review"),
        ("under_review", "Under Review"),
        ("upheld", "Upheld — Grade Changed"),
        ("denied", "Denied — Grade Stands"),
        ("withdrawn", "Withdrawn by Student"),
    ]

    attempt = models.ForeignKey(
        "AssessmentAttempt",
        on_delete=models.CASCADE,
        related_name="appeals",
    )
    student = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.CASCADE,
        related_name="grade_appeals",
    )
    reason = models.TextField(help_text="Student's reason for the appeal.")
    # Specific question(s) being appealed
    appealed_answers = models.ManyToManyField(
        "AttemptAnswer",
        blank=True,
        related_name="appeals",
    )

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="pending")

    # Reviewer
    reviewed_by = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="appeals_reviewed",
    )
    review_notes = models.TextField(blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)

    # Deadline for submission
    appeal_deadline = models.DateTimeField(
        help_text="Appeals must be submitted within this window after grade publication.",
    )

    # Original score preserved
    original_score = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    revised_score = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Appeal by {self.student} for {self.attempt}"
