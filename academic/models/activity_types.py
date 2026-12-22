"""Phase 3 Moodle-parity activity models: Assignment and Lesson.

Both models belong to a CourseOffering. Their placement in a course section is
the unified Phase 0 Activity row, created by signals like ContentItem and
Assessment placements.
"""
import os
import uuid
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

from core.constants import DEFAULT_PASS_MARK

# ---------------------------------------------------------------------------
# Assignment
# ---------------------------------------------------------------------------

class Assignment(models.Model):
    offering = models.ForeignKey(
        "academic.CourseOffering", on_delete=models.CASCADE,
        related_name="assignments",
    )
    title = models.CharField(max_length=255)
    intro = models.TextField(blank=True)
    is_published = models.BooleanField(default=True)

    open_at = models.DateTimeField(null=True, blank=True)
    due_at = models.DateTimeField(null=True, blank=True)
    cutoff_at = models.DateTimeField(null=True, blank=True)
    grading_due_at = models.DateTimeField(null=True, blank=True)

    max_grade = models.DecimalField(max_digits=7, decimal_places=2, default=100)
    # TOE default pass mark (70) — core.constants.DEFAULT_PASS_MARK is the
    # single source of truth, shared with assessment passing scores.
    pass_grade = models.DecimalField(
        max_digits=7, decimal_places=2, default=DEFAULT_PASS_MARK,
    )
    grade_component = models.ForeignKey(
        "academic.AssessmentComponent", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="assignments",
    )

    submission_drafts_allowed = models.BooleanField(default=True)
    max_attempts = models.PositiveSmallIntegerField(
        default=1, help_text="0 = unlimited attempts.",
    )
    allow_reopen = models.BooleanField(default=False)
    submission_statement_enabled = models.BooleanField(default=False)
    statement_text = models.TextField(blank=True)

    group_submission = models.BooleanField(default=False)
    group_set = models.ForeignKey(
        "academic.GroupSet", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="assignments",
    )
    require_all_members_submit = models.BooleanField(default=True)

    # P0c: when on, each submission is originality-checked automatically
    # at submit time (internal peer comparison; see originality_service).
    originality_check_enabled = models.BooleanField(default=False)

    blind_marking = models.BooleanField(default=False)
    # P0c (Blackboard parity): a discussion thread on the assignment.
    # Mutually exclusive with blind marking — a named, course-visible
    # conversation cannot coexist with anonymous grading (see clean()).
    class_conversations_enabled = models.BooleanField(default=False)
    hide_grader = models.BooleanField(default=False)
    marking_workflow = models.BooleanField(default=False)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="assignments_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.title

    def clean(self):
        errors = {}
        if self.max_grade is not None and self.max_grade <= 0:
            errors["max_grade"] = "Max grade must be greater than zero."
        if (self.pass_grade is not None and self.max_grade is not None
                and self.pass_grade > self.max_grade):
            errors["pass_grade"] = "Pass grade cannot exceed max grade."
        if self.group_submission:
            if self.group_set_id is None:
                errors["group_set"] = "Group submission needs a group set."
            elif (self.offering_id and self.group_set.offering_id != self.offering_id):
                errors["group_set"] = (
                    "The group set must belong to the assignment's offering."
                )
        if self.grade_component_id and self.offering_id:
            if self.grade_component.course_offering_id != self.offering_id:
                errors["grade_component"] = (
                    "The grade component must belong to the same offering."
                )
        if self.cutoff_at and self.due_at and self.cutoff_at < self.due_at:
            errors["cutoff_at"] = "Cutoff cannot be before the due date."
        if self.class_conversations_enabled and self.blind_marking:
            errors["class_conversations_enabled"] = (
                "Class conversations cannot be enabled while blind "
                "marking is on; turn one of them off."
            )
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)


class AssignmentSubmission(models.Model):
    STATUS_CHOICES = [
        ("new", "New"),
        ("draft", "Draft"),
        ("submitted", "Submitted"),
        ("reopened", "Reopened"),
    ]

    assignment = models.ForeignKey(
        Assignment, on_delete=models.CASCADE, related_name="submissions",
    )
    student = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name="assignment_submissions",
    )
    group = models.ForeignKey(
        "academic.CourseGroup", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="assignment_submissions",
    )
    attempt_number = models.PositiveSmallIntegerField(default=1)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="draft")
    is_latest = models.BooleanField(default=True)
    text_content = models.TextField(blank=True)
    files = models.JSONField(default=list, blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    is_late = models.BooleanField(default=False)
    reopened_at = models.DateTimeField(null=True, blank=True)
    reopened_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name="assignment_submissions_reopened",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["assignment", "student", "is_latest"]),
            models.Index(fields=["assignment", "group", "is_latest"]),
        ]

    def __str__(self):
        return f"{self.assignment.title} — submission #{self.pk}"


class AssignmentSubmissionMember(models.Model):
    submission = models.ForeignKey(
        AssignmentSubmission, on_delete=models.CASCADE, related_name="members",
    )
    student = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name="assignment_submission_memberships",
    )
    submitted = models.BooleanField(default=False)
    submitted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        unique_together = [("submission", "student")]
        ordering = ["submission", "student"]

    def __str__(self):
        return f"Submission #{self.submission_id} / {self.student_id}"


class AssignmentGrade(models.Model):
    WORKFLOW_CHOICES = [
        ("notmarked", "Not marked"),
        ("inmarking", "In marking"),
        ("readyforrelease", "Ready for release"),
        ("released", "Released"),
    ]

    assignment = models.ForeignKey(
        Assignment, on_delete=models.CASCADE, related_name="grades",
    )
    submission = models.ForeignKey(
        AssignmentSubmission, on_delete=models.CASCADE, related_name="grades",
    )
    student = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name="assignment_grades",
    )
    grader = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="assignment_grades_marked",
    )
    raw_grade = models.DecimalField(
        max_digits=7, decimal_places=2, null=True, blank=True,
    )
    penalty_pct = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal("0.00"),
    )
    final_grade = models.DecimalField(
        max_digits=7, decimal_places=2, null=True, blank=True,
    )
    feedback_comment = models.TextField(blank=True)
    feedback_files = models.JSONField(default=list, blank=True)
    # P0a: per-criterion rubric scores as graded:
    # [{"criterion_id": int, "level_label": str, "points": number}, ...]
    rubric_scores = models.JSONField(default=list, blank=True)
    workflow_state = models.CharField(
        max_length=20, choices=WORKFLOW_CHOICES, default="notmarked",
    )
    marked_at = models.DateTimeField(null=True, blank=True)
    released_at = models.DateTimeField(null=True, blank=True)
    released_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="assignment_grades_released",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]
        unique_together = [("assignment", "student")]
        indexes = [
            models.Index(fields=["assignment", "workflow_state"]),
        ]

    def __str__(self):
        return f"{self.assignment.title} — student {self.student_id}: {self.final_grade}"


def assignment_file_path(instance, filename):
    ext = os.path.splitext(filename)[1].lower()
    return f"assignment_files/{instance.kind}/{uuid.uuid4().hex}{ext}"


class AssignmentFile(models.Model):
    """An uploaded submission file or staff feedback file for an assignment."""

    KIND_CHOICES = [
        ("submission", "Submission file"),
        ("feedback", "Feedback file"),
    ]

    kind = models.CharField(max_length=20, choices=KIND_CHOICES)
    submission = models.ForeignKey(
        AssignmentSubmission, on_delete=models.CASCADE,
        null=True, blank=True, related_name="attachments",
    )
    grade = models.ForeignKey(
        AssignmentGrade, on_delete=models.CASCADE,
        null=True, blank=True, related_name="feedback_attachments",
    )
    file = models.FileField(upload_to=assignment_file_path)
    original_name = models.CharField(max_length=255)
    content_type = models.CharField(max_length=100, blank=True)
    size = models.PositiveBigIntegerField(default=0)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name="assignment_files_uploaded",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]

    def __str__(self):
        return f"{self.kind}: {self.original_name}"

    def clean(self):
        errors = {}
        if self.kind == "submission":
            if not self.submission_id or self.grade_id:
                errors["kind"] = "Submission files need a submission and no grade."
        elif self.kind == "feedback":
            if not self.grade_id or self.submission_id:
                errors["kind"] = "Feedback files need a grade and no submission."
        else:
            errors["kind"] = "Invalid file kind."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)


class AssignmentExtension(models.Model):
    assignment = models.ForeignKey(
        Assignment, on_delete=models.CASCADE, related_name="extensions",
    )
    student = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name="assignment_extensions",
    )
    new_due_at = models.DateTimeField()
    reason = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="assignment_extensions_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("assignment", "student")]
        ordering = ["assignment", "student"]

    def __str__(self):
        return f"Extension for {self.student_id} on {self.assignment_id}"


# ---------------------------------------------------------------------------
# Lesson
# ---------------------------------------------------------------------------

class Lesson(models.Model):
    STATUS_CHOICES = [
        ("draft", "Draft"),
        ("published", "Published"),
        ("closed", "Closed"),
    ]

    offering = models.ForeignKey(
        "academic.CourseOffering", on_delete=models.CASCADE,
        related_name="lessons",
    )
    title = models.CharField(max_length=255)
    intro = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="published")

    practice = models.BooleanField(default=False)
    password = models.CharField(max_length=64, blank=True)
    depends_on = models.ForeignKey(
        "self", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="dependents",
    )

    grade_enabled = models.BooleanField(default=True)
    max_grade = models.DecimalField(max_digits=7, decimal_places=2, default=100)
    pass_grade = models.DecimalField(
        max_digits=7, decimal_places=2, default=DEFAULT_PASS_MARK,
    )
    max_attempts = models.PositiveSmallIntegerField(
        default=0, help_text="0 = unlimited attempts.",
    )
    use_max_grade = models.BooleanField(default=False)
    time_limit_minutes = models.PositiveIntegerField(null=True, blank=True)

    available_at = models.DateTimeField(null=True, blank=True)
    deadline_at = models.DateTimeField(null=True, blank=True)

    allow_review = models.BooleanField(default=True)
    progress_bar = models.BooleanField(default=True)
    min_questions = models.PositiveSmallIntegerField(default=0)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="lessons_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.title

    def clean(self):
        errors = {}
        if self.max_grade is not None and self.max_grade <= 0:
            errors["max_grade"] = "Max grade must be greater than zero."
        if (self.pass_grade is not None and self.max_grade is not None
                and self.pass_grade > self.max_grade):
            errors["pass_grade"] = "Pass grade cannot exceed max grade."
        if self.depends_on_id and self.depends_on_id == self.pk:
            errors["depends_on"] = "A lesson cannot depend on itself."
        if self.depends_on_id and self.offering_id:
            if self.depends_on.offering_id != self.offering_id:
                errors["depends_on"] = (
                    "The prerequisite lesson must belong to the same offering."
                )
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)


class LessonPage(models.Model):
    PAGE_TYPES = [
        ("content", "Content page"),
        ("question", "Question page"),
        ("cluster", "Cluster start"),
        ("end_cluster", "Cluster end"),
        ("end_branch", "Branch end"),
        ("end_lesson", "End of lesson"),
    ]

    lesson = models.ForeignKey(
        Lesson, on_delete=models.CASCADE, related_name="pages",
    )
    title = models.CharField(max_length=255, blank=True)
    page_type = models.CharField(
        max_length=20, choices=PAGE_TYPES, default="content",
    )
    content = models.TextField(blank=True)
    order = models.PositiveIntegerField(default=0)
    prev_page = models.ForeignKey(
        "self", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="+",
    )
    next_page = models.ForeignKey(
        "self", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="+",
    )
    points = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("1.00"))
    options = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["lesson", "order", "id"]

    def __str__(self):
        return f"{self.lesson.title} / {self.title or self.page_type}"

    def clean(self):
        errors = {}
        if self.prev_page_id and self.lesson_id:
            if self.prev_page.lesson_id != self.lesson_id:
                errors["prev_page"] = "Previous page must belong to the same lesson."
        if self.next_page_id and self.lesson_id:
            if self.next_page.lesson_id != self.lesson_id:
                errors["next_page"] = "Next page must belong to the same lesson."
        if self.points is not None and self.points <= 0:
            errors["points"] = "Page points must be greater than zero."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)


class LessonAnswer(models.Model):
    JUMP_TYPES = [
        ("next", "Next page"),
        ("page", "Jump to page"),
        ("end_lesson", "End of lesson"),
        ("end_cluster", "End of cluster"),
    ]

    page = models.ForeignKey(
        LessonPage, on_delete=models.CASCADE, related_name="answers",
    )
    answer = models.TextField()
    response = models.TextField(blank=True)
    grade_fraction = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal("0.00"),
    )
    jump_type = models.CharField(max_length=20, choices=JUMP_TYPES, default="next")
    jump_to = models.ForeignKey(
        LessonPage, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="+",
    )
    sort_order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["page", "sort_order", "id"]

    def __str__(self):
        return f"{self.page_id}: {self.answer[:40]}"

    def clean(self):
        errors = {}
        if self.grade_fraction is not None and (
            self.grade_fraction < 0 or self.grade_fraction > 1
        ):
            errors["grade_fraction"] = "Grade fraction must be between 0 and 1."
        if self.jump_type == "page":
            if self.jump_to_id is None:
                errors["jump_to"] = "Page jumps need a target page."
            elif self.page_id and self.jump_to.lesson_id != self.page.lesson_id:
                errors["jump_to"] = "Jump target must belong to the same lesson."
        elif self.jump_to_id and self.page_id:
            if self.jump_to.lesson_id != self.page.lesson_id:
                errors["jump_to"] = "Jump target must belong to the same lesson."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)


class LessonAttempt(models.Model):
    STATUS_CHOICES = [
        ("in_progress", "In progress"),
        ("completed", "Completed"),
        ("abandoned", "Abandoned"),
    ]

    lesson = models.ForeignKey(
        Lesson, on_delete=models.CASCADE, related_name="attempts",
    )
    student = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name="lesson_attempts",
    )
    attempt_number = models.PositiveSmallIntegerField(default=1)
    status = models.CharField(
        max_length=20, choices=STATUS_CHOICES, default="in_progress",
    )
    current_page = models.ForeignKey(
        LessonPage, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="+",
    )
    started_at = models.DateTimeField(default=timezone.now)
    deadline_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    score = models.DecimalField(max_digits=7, decimal_places=2, null=True, blank=True)
    max_score = models.DecimalField(max_digits=7, decimal_places=2, null=True, blank=True)
    passed = models.BooleanField(null=True, blank=True)
    time_spent_seconds = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["-started_at", "-id"]
        unique_together = [("lesson", "student", "attempt_number")]
        indexes = [
            models.Index(fields=["lesson", "student"]),
            models.Index(fields=["status", "deadline_at"]),
        ]

    def __str__(self):
        return f"{self.student_id} — {self.lesson.title} #{self.attempt_number}"


class LessonTimer(models.Model):
    attempt = models.OneToOneField(
        LessonAttempt, on_delete=models.CASCADE, related_name="timer",
    )
    started_at = models.DateTimeField(default=timezone.now)
    last_activity_at = models.DateTimeField(default=timezone.now)
    elapsed_seconds = models.PositiveIntegerField(default=0)
    time_limit_seconds = models.PositiveIntegerField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Timer for lesson attempt #{self.attempt_id}"


class LessonAttemptAnswer(models.Model):
    attempt = models.ForeignKey(
        LessonAttempt, on_delete=models.CASCADE, related_name="answers",
    )
    page = models.ForeignKey(
        LessonPage, on_delete=models.CASCADE, related_name="attempt_answers",
    )
    answer = models.ForeignKey(
        LessonAnswer, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="attempt_answers",
    )
    user_answer = models.TextField(blank=True)
    is_correct = models.BooleanField(default=False)
    score = models.DecimalField(max_digits=7, decimal_places=2, default=Decimal("0.00"))
    attempt_count = models.PositiveSmallIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["attempt", "created_at", "id"]

    def __str__(self):
        return f"Attempt #{self.attempt_id} page {self.page_id}"


class LessonGrade(models.Model):
    lesson = models.ForeignKey(
        Lesson, on_delete=models.CASCADE, related_name="grades",
    )
    student = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name="lesson_grades",
    )
    grade = models.DecimalField(max_digits=7, decimal_places=2)
    max_grade = models.DecimalField(max_digits=7, decimal_places=2)
    passed = models.BooleanField(default=False)
    attempt = models.ForeignKey(
        LessonAttempt, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="grades",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("lesson", "student")]
        ordering = ["lesson", "student"]

    def __str__(self):
        return f"{self.student_id} — {self.lesson.title}: {self.grade}"


class LessonOverride(models.Model):
    lesson = models.ForeignKey(
        Lesson, on_delete=models.CASCADE, related_name="overrides",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name="lesson_overrides",
    )
    time_limit_minutes = models.PositiveIntegerField(null=True, blank=True)
    max_attempts = models.PositiveSmallIntegerField(null=True, blank=True)
    allow_review = models.BooleanField(null=True, blank=True)
    reason = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="lesson_overrides_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("lesson", "user")]
        ordering = ["lesson", "user"]

    def __str__(self):
        return f"Lesson override for {self.user_id} on {self.lesson_id}"


# ---------------------------------------------------------------------------
# Choice (Moodle mod/choice: single-question poll)
# ---------------------------------------------------------------------------

class Choice(models.Model):
    RESULTS_VISIBILITY_CHOICES = [
        ("never", "Never"),
        ("after_submit", "After students answer"),
        ("after_close", "After the choice closes"),
        ("always", "Always"),
    ]

    offering = models.ForeignKey(
        "academic.CourseOffering", on_delete=models.CASCADE,
        related_name="choices",
    )
    title = models.CharField(max_length=255)
    intro = models.TextField(blank=True)
    is_published = models.BooleanField(default=True)

    allow_multiple = models.BooleanField(default=False)
    allow_update = models.BooleanField(default=False)
    limit_answers = models.BooleanField(default=False)
    include_inactive = models.BooleanField(default=False)
    results_visibility = models.CharField(
        max_length=20, choices=RESULTS_VISIBILITY_CHOICES,
        default="after_submit",
    )
    time_open = models.DateTimeField(null=True, blank=True)
    time_close = models.DateTimeField(null=True, blank=True)
    completion_submit = models.BooleanField(default=False)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="choices_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["offering", "is_published"]),
        ]

    def __str__(self):
        return self.title

    def clean(self):
        errors = {}
        if self.time_open and self.time_close and self.time_close < self.time_open:
            errors["time_close"] = "Close time cannot be before open time."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)


class ChoiceOption(models.Model):
    choice = models.ForeignKey(
        Choice, on_delete=models.CASCADE, related_name="options",
    )
    text = models.TextField()
    max_answers = models.PositiveIntegerField(
        null=True, blank=True,
        help_text="Maximum answers for this option when answer limits are on. Blank = unlimited.",
    )
    sort_order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["choice", "sort_order", "id"]

    def __str__(self):
        return f"{self.choice_id}: {self.text[:40]}"

    def clean(self):
        errors = {}
        if not (self.text or "").strip():
            errors["text"] = "Option text is required."
        if self.max_answers is not None and self.max_answers < 1:
            errors["max_answers"] = "Max answers must be at least 1."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)


class ChoiceAnswer(models.Model):
    choice = models.ForeignKey(
        Choice, on_delete=models.CASCADE, related_name="answers",
    )
    option = models.ForeignKey(
        ChoiceOption, on_delete=models.CASCADE, related_name="answers",
    )
    student = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name="choice_answers",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["choice", "student", "option"]
        unique_together = [("choice", "option", "student")]
        indexes = [
            models.Index(fields=["choice", "student"]),
            models.Index(fields=["option", "student"]),
        ]

    def __str__(self):
        return f"{self.student_id} -> option {self.option_id} ({self.choice_id})"

    def clean(self):
        if (self.option_id and self.choice_id
                and self.option.choice_id != self.choice_id):
            raise ValidationError(
                {"option": "The option must belong to the same choice."}
            )

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)


# ---------------------------------------------------------------------------
# Feedback (Moodle mod/feedback: survey / questionnaire)
# ---------------------------------------------------------------------------

class Feedback(models.Model):
    offering = models.ForeignKey(
        "academic.CourseOffering", on_delete=models.CASCADE,
        related_name="feedbacks",
    )
    title = models.CharField(max_length=255)
    intro = models.TextField(blank=True)
    is_published = models.BooleanField(default=True)
    anonymous = models.BooleanField(
        default=False,
        help_text="Hide student names in staff results.",
    )
    multiple_submissions = models.BooleanField(default=False)
    time_open = models.DateTimeField(null=True, blank=True)
    time_close = models.DateTimeField(null=True, blank=True)
    completion_submit = models.BooleanField(default=False)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="feedbacks_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["offering", "is_published"]),
        ]

    def __str__(self):
        return self.title

    def clean(self):
        errors = {}
        if self.time_open and self.time_close and self.time_close < self.time_open:
            errors["time_close"] = "Close time cannot be before open time."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)


class FeedbackQuestion(models.Model):
    QUESTION_TYPE_CHOICES = [
        ("text", "Short text"),
        ("textarea", "Long text"),
        ("numeric", "Number"),
        ("multichoice", "Single choice"),
        ("checkbox", "Checkboxes"),
        ("dropdown", "Drop-down"),
        ("yesno", "Yes / No"),
        ("likert", "Likert scale"),
    ]

    LIKERT_MIN_POINTS = 2
    LIKERT_MAX_POINTS = 10
    LIKERT_DEFAULT_MIN_LABEL = "Strongly disagree"
    LIKERT_DEFAULT_MAX_LABEL = "Strongly agree"

    feedback = models.ForeignKey(
        Feedback, on_delete=models.CASCADE, related_name="questions",
    )
    text = models.TextField()
    question_type = models.CharField(
        max_length=20, choices=QUESTION_TYPE_CHOICES, default="text",
    )
    required = models.BooleanField(default=False)
    sort_order = models.PositiveIntegerField(default=0)
    # Likert scale config (question_type="likert"); answers store the
    # chosen point (1..likert_points) in FeedbackAnswer.number_value.
    likert_points = models.PositiveSmallIntegerField(default=5)
    likert_min_label = models.CharField(
        max_length=100, default="Strongly disagree", blank=True,
    )
    likert_max_label = models.CharField(
        max_length=100, default="Strongly agree", blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["feedback", "sort_order", "id"]

    def __str__(self):
        return f"{self.feedback_id}: {self.text[:40]}"

    def clean(self):
        errors = {}
        if not (self.text or "").strip():
            errors["text"] = "Question text is required."
        if self.question_type == "likert":
            points = self.likert_points
            if (not isinstance(points, int) or isinstance(points, bool)
                    or not self.LIKERT_MIN_POINTS <= points
                    <= self.LIKERT_MAX_POINTS):
                errors["likert_points"] = (
                    f"Likert scale needs {self.LIKERT_MIN_POINTS}–"
                    f"{self.LIKERT_MAX_POINTS} points."
                )
            # Blank endpoint labels fall back to the defaults rather
            # than erroring: authoring UIs may clear them.
            if not (self.likert_min_label or "").strip():
                self.likert_min_label = self.LIKERT_DEFAULT_MIN_LABEL
            if not (self.likert_max_label or "").strip():
                self.likert_max_label = self.LIKERT_DEFAULT_MAX_LABEL
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)


class FeedbackOption(models.Model):
    question = models.ForeignKey(
        FeedbackQuestion, on_delete=models.CASCADE, related_name="options",
    )
    text = models.TextField()
    sort_order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["question", "sort_order", "id"]

    def __str__(self):
        return f"{self.question_id}: {self.text[:40]}"

    def clean(self):
        if not (self.text or "").strip():
            raise ValidationError({"text": "Option text is required."})

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)


class FeedbackResponse(models.Model):
    feedback = models.ForeignKey(
        Feedback, on_delete=models.CASCADE, related_name="responses",
    )
    student = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name="feedback_responses",
    )
    submitted_at = models.DateTimeField(default=timezone.now)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-submitted_at", "-id"]
        indexes = [
            models.Index(fields=["feedback", "student"]),
        ]

    def __str__(self):
        return f"{self.student_id} -> feedback {self.feedback_id}"


class FeedbackAnswer(models.Model):
    response = models.ForeignKey(
        FeedbackResponse, on_delete=models.CASCADE, related_name="answers",
    )
    question = models.ForeignKey(
        FeedbackQuestion, on_delete=models.CASCADE, related_name="answers",
    )
    text_value = models.TextField(blank=True)
    number_value = models.DecimalField(
        max_digits=14, decimal_places=4, null=True, blank=True,
    )
    selected_options = models.ManyToManyField(
        FeedbackOption, blank=True, related_name="answers",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["response", "question__sort_order", "question_id"]
        unique_together = [("response", "question")]

    def __str__(self):
        return f"Answer {self.question_id} in response {self.response_id}"

    def clean(self):
        if (self.response_id and self.question_id
                and self.question.feedback_id != self.response.feedback_id):
            raise ValidationError(
                {"question": "The question must belong to the same feedback."}
            )

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)
