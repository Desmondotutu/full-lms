"""
TG-3.2: Assessment Attempt Engine

Server-authoritative timing, idempotent autosave, resume-after-disconnect,
attempt snapshots, and submission handling.
"""
from uuid import uuid4

from django.db import models
from django.utils import timezone


def _new_receipt_id() -> str:
    """Default callable for ``SubmissionReceipt.receipt_id``.

    Must be module-level and named so Django can serialize it into a
    migration; a lambda or an evaluated expression cannot be.
    """
    return uuid4().hex


# ---------------------------------------------------------------------------
# Assessment Attempt
# ---------------------------------------------------------------------------

class AssessmentAttempt(models.Model):
    """
    A student's attempt at an assessment.

    The server is the sole authority for timing. The client clock is
    informational only and not trusted for enforcement.
    """

    STATUS_CHOICES = [
        ("in_progress", "In Progress"),
        ("submitted", "Submitted"),
        ("timed_out", "Timed Out — Auto-Submitted"),
        ("abandoned", "Abandoned"),
    ]

    assessment = models.ForeignKey(
        "Assessment", on_delete=models.CASCADE, related_name="attempts",
    )
    student = models.ForeignKey(
        "accounts.CustomUser", on_delete=models.CASCADE, related_name="assessment_attempts",
    )
    # Sprint 27 (Mapping §15.1 row #5) — group attempts. When the
    # assessment is a group assignment this attempt is *shared*: every
    # member of ``group`` may answer it, and the one resulting score is
    # what each member's gradebook row receives. ``student`` stays as the
    # creator so the auditable "who started it" fact is never lost.
    group = models.ForeignKey(
        "academic.CourseGroup", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="group_assessment_attempts",
        help_text="The course group this attempt is shared by (group assessments only).",
    )
    attempt_number = models.PositiveIntegerField(default=1)

    # Server-authoritative timing
    started_at = models.DateTimeField(default=timezone.now)
    deadline_at = models.DateTimeField(
        help_text="Absolute server deadline for this attempt (including accommodations).",
    )
    # When the attempt was last active (for disconnect detection)
    last_activity_at = models.DateTimeField(default=timezone.now)
    # Total accumulated time spent (pauses on disconnect)
    accumulated_time_seconds = models.PositiveIntegerField(default=0)

    # Grace period for reconnection (configurable, default 5 minutes)
    grace_period_minutes = models.PositiveIntegerField(default=5)

    # Current section / question the student is on
    current_section_order = models.PositiveIntegerField(default=0)
    current_question_order = models.PositiveIntegerField(default=0)

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="in_progress")
    is_preview = models.BooleanField(
        default=False,
        help_text="Preview attempts are excluded from attempts, grades and reports.",
    )

    # Submission
    submitted_at = models.DateTimeField(null=True, blank=True)
    idempotency_key = models.CharField(
        max_length=64, unique=True, null=True, blank=True,
        help_text="Prevents duplicate submissions.",
    )

    # Score (populated after objective scoring)
    total_score = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    percentage = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    passed = models.BooleanField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("assessment", "student", "attempt_number")]
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["assessment", "student"]),
            models.Index(fields=["status", "deadline_at"]),
            models.Index(fields=["assessment", "group"]),
        ]

    def __str__(self):
        return f"{self.student} — {self.assessment.title} (attempt #{self.attempt_number})"

    @property
    def is_timed_out(self) -> bool:
        """Check if the attempt has exceeded its time limit."""
        return timezone.now() > self.deadline_at

    @property
    def remaining_seconds(self) -> int:
        """Seconds remaining before deadline."""
        if self.is_timed_out:
            return 0
        return max(0, int((self.deadline_at - timezone.now()).total_seconds()))

    @property
    def is_within_grace_period(self) -> bool:
        """True if disconnected but still within reconnection grace period."""
        if self.status != "in_progress":
            return False
        grace_deadline = self.last_activity_at + timezone.timedelta(
            minutes=self.grace_period_minutes
        )
        return timezone.now() <= grace_deadline

    def reset_idempotency_key(self) -> str:
        """Generate a new idempotency key for submission."""
        self.idempotency_key = uuid4().hex
        self.save(update_fields=["idempotency_key"])
        return self.idempotency_key

    def record_activity(self):
        """Update last_activity_at to extend the grace period."""
        self.last_activity_at = timezone.now()
        self.save(update_fields=["last_activity_at"])


# ---------------------------------------------------------------------------
# Attempt Snapshot (immutable record of assessment state at start)
# ---------------------------------------------------------------------------

class AttemptSnapshot(models.Model):
    """
    Immutable snapshot of the full assessment configuration at attempt start.

    QA-GATE-3.2: Question-bank edits after attempt start do NOT affect
    existing attempts — they reference this snapshot.
    """

    attempt = models.OneToOneField(
        AssessmentAttempt, on_delete=models.CASCADE, related_name="snapshot",
    )
    # Full assessment structure frozen at attempt start
    assessment_data = models.JSONField(
        help_text="Complete assessment config including sections, questions, options, and randomization state.",
    )
    # Seed used for randomization (ensures reproducibility)
    randomization_seed = models.CharField(max_length=64)

    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Snapshot for {self.attempt}"


# ---------------------------------------------------------------------------
# Attempt Answer
# ---------------------------------------------------------------------------

class AttemptAnswer(models.Model):
    """
    A student's answer to a single question within an attempt.
    """

    STATUS_CHOICES = [
        ("unanswered", "Unanswered"),
        ("saved", "Saved (Draft)"),
        ("submitted", "Submitted"),
        ("flagged", "Flagged for Review"),
    ]

    attempt = models.ForeignKey(
        AssessmentAttempt, on_delete=models.CASCADE, related_name="answers",
    )
    question_version = models.ForeignKey(
        "QuestionVersion", on_delete=models.SET_NULL, null=True,
        related_name="attempt_answers",
    )
    section_order = models.PositiveIntegerField(default=0)
    question_order = models.PositiveIntegerField(default=0)

    # The answer — structure varies by question_type:
    #   mcq_single: {"selected_option_id": "opt_a"}
    #   mcq_multi: {"selected_option_ids": ["opt_a", "opt_c"]}
    #   true_false: {"answer": true}
    #   fill_blank: {"answers": [{"blank_index": 0, "text": "Paris"}]}
    #   essay: {"text": "..."}
    #   ordering: {"ordered_item_ids": ["c", "a", "b"]}
    #   matching: {"pairs": [{"left_id": "l1", "right_id": "r2"}]}
    #   passage_based: {"sub_answers": [...]}
    answer_data = models.JSONField(null=True, blank=True)

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="unanswered")

    # Sprint 27 — objective auto-grading. ``score`` is the points the
    # engine awarded for this answer; ``is_correct`` is the binary the
    # question-analysis statistics run on. Both stay null for manually
    # marked types (essay, passage) — the grader never invents a score
    # a human marker should give.
    score = models.DecimalField(
        max_digits=7, decimal_places=2, null=True, blank=True,
        help_text="Awarded points for this answer (objective auto-grade).",
    )
    is_correct = models.BooleanField(
        null=True, blank=True,
        help_text="Whether the answer matched the key (objective types only).",
    )

    # Time tracking per question
    time_spent_seconds = models.PositiveIntegerField(default=0)

    # Autosave metadata
    last_saved_at = models.DateTimeField(null=True, blank=True)
    save_version = models.PositiveIntegerField(
        default=0, help_text="Incremented on each save.",
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("attempt", "question_version")]
        ordering = ["attempt", "section_order", "question_order"]

    def __str__(self):
        return f"{self.attempt} / Q#{self.question_version_id}"


# ---------------------------------------------------------------------------
# Autosave Record (receipt tracking)
# ---------------------------------------------------------------------------

class AttemptAutosave(models.Model):
    """
    Record of an autosave operation for idempotency verification.
    Each save gets a unique receipt that the client stores.
    """

    attempt = models.ForeignKey(
        AssessmentAttempt, on_delete=models.CASCADE, related_name="autosave_records",
    )
    idempotency_key = models.CharField(max_length=64, unique=True)
    # Snapshot of saved state at this point
    saved_state = models.JSONField()
    # The confirmed answer version at save time
    answers_saved = models.JSONField(
        help_text="Mapping of question_version_id → save_version",
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Autosave {self.idempotency_key[:8]}... for {self.attempt}"


# ---------------------------------------------------------------------------
# Submission Receipt
# ---------------------------------------------------------------------------

class SubmissionReceipt(models.Model):
    """
    Proof of final submission — returned to the student as confirmation.
    """

    attempt = models.OneToOneField(
        AssessmentAttempt, on_delete=models.CASCADE, related_name="receipt",
        null=True, blank=True,
    )
    # P0a: receipts also cover academic Assignment submissions. Exactly
    # one of ``attempt`` / ``assignment_submission`` is set per row.
    assignment_submission = models.OneToOneField(
        "academic.AssignmentSubmission", on_delete=models.CASCADE,
        related_name="receipt", null=True, blank=True,
    )
    # Named callable rather than ``default=uuid4().hex``: the latter evaluates
    # ONCE at import, so every ``makemigrations`` run saw a brand-new literal
    # default and emitted a fresh AlterField migration (seven of them had
    # accumulated, each pinning a different random hex — and every row created
    # without an explicit receipt_id got the same colliding value).
    receipt_id = models.CharField(
        max_length=64, unique=True, default=_new_receipt_id,
    )
    submitted_at = models.DateTimeField(default=timezone.now)

    # Summary
    sections_completed = models.PositiveIntegerField(default=0)
    total_questions = models.PositiveIntegerField(default=0)
    questions_answered = models.PositiveIntegerField(default=0)
    questions_flagged = models.PositiveIntegerField(default=0)
    time_spent_total_seconds = models.PositiveIntegerField(default=0)

    # Delivery
    email_sent = models.BooleanField(default=False)
    email_sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-submitted_at"]

    @property
    def kind(self) -> str:
        return "assignment" if self.assignment_submission_id else "assessment"

    @property
    def student(self):
        if self.assignment_submission_id:
            return self.assignment_submission.student
        if self.attempt_id:
            return self.attempt.student
        return None

    def __str__(self):
        target = self.assignment_submission if self.assignment_submission_id else self.attempt
        return f"Receipt {self.receipt_id[:8]}... for {target}"

    def save(self, *args, **kwargs):
        # Belt-and-braces for a row explicitly constructed with
        # ``receipt_id=""``; the field default handles the normal path.
        if not self.receipt_id:
            self.receipt_id = _new_receipt_id()
        super().save(*args, **kwargs)
