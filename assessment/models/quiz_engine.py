"""Phase 2 quiz delivery models layered over the existing assessment engine."""
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone


class AssessmentSlot(models.Model):
    """One question slot on a quiz page.

    A slot can point to a specific QuestionVersion, resolve the latest ready
    version of a QuestionBankEntry, or pick questions from a random set.
    """

    REFERENCE_MODES = [
        ("specific", "Specific version"),
        ("latest", "Latest ready version"),
        ("random", "Random set"),
    ]

    assessment = models.ForeignKey(
        "assessment.Assessment", on_delete=models.CASCADE, related_name="slots",
    )
    section = models.ForeignKey(
        "assessment.AssessmentSection", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="slots",
    )
    slot_number = models.PositiveIntegerField(default=1)
    page = models.PositiveIntegerField(default=1)
    display_number = models.CharField(max_length=40, blank=True, default="")
    require_previous = models.BooleanField(default=False)
    max_mark = models.DecimalField(
        max_digits=7, decimal_places=2, null=True, blank=True,
    )
    reference_mode = models.CharField(
        max_length=20, choices=REFERENCE_MODES, default="specific",
    )
    question_version = models.ForeignKey(
        "assessment.QuestionVersion", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="quiz_slots",
    )
    bank_entry = models.ForeignKey(
        "assessment.QuestionBankEntry", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="quiz_slots",
    )
    set_reference = models.ForeignKey(
        "assessment.QuestionSetReference", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="quiz_slots",
    )
    random_count = models.PositiveIntegerField(null=True, blank=True)
    sort_order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["assessment", "page", "sort_order", "slot_number"]
        unique_together = [("assessment", "slot_number")]

    def __str__(self):
        return f"{self.assessment_id} slot {self.slot_number}"

    def clean(self):
        errors = {}
        if self.slot_number < 1:
            errors["slot_number"] = "Slot number must be at least 1."
        if self.page < 1:
            errors["page"] = "Page must be at least 1."
        if self.max_mark is not None and self.max_mark <= 0:
            errors["max_mark"] = "Max mark must be greater than zero."
        if (self.section_id and self.assessment_id
                and self.section.assessment_id != self.assessment_id):
            errors["section"] = "The section must belong to the same assessment."
        if self.reference_mode == "specific" and not self.question_version_id:
            errors["question_version"] = "Specific slots need a question version."
        if self.reference_mode == "latest" and not (
            self.bank_entry_id or self.question_version_id
        ):
            errors["bank_entry"] = "Latest slots need a bank entry or version."
        if self.reference_mode == "random":
            if not self.set_reference_id:
                errors["set_reference"] = "Random slots need a set reference."
            if self.random_count is not None and self.random_count < 1:
                errors["random_count"] = "Random count must be at least 1."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def configured_mark(self):
        if self.max_mark is not None:
            return self.max_mark
        if self.question_version_id:
            return self.question_version.default_mark or self.question_version.points
        return Decimal("1.00")


class AssessmentFeedbackBand(models.Model):
    """Overall feedback band by percentage range, inclusive."""

    assessment = models.ForeignKey(
        "assessment.Assessment", on_delete=models.CASCADE,
        related_name="feedback_bands",
    )
    min_grade_pct = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    max_grade_pct = models.DecimalField(max_digits=5, decimal_places=2, default=100)
    feedback = models.TextField()
    feedback_format = models.CharField(max_length=20, default="html")
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["assessment", "sort_order", "id"]

    def __str__(self):
        return f"{self.min_grade_pct}-{self.max_grade_pct}% for assessment {self.assessment_id}"


class AssessmentOverride(models.Model):
    """Per-user or per-group override of access and timing settings."""

    assessment = models.ForeignKey(
        "assessment.Assessment", on_delete=models.CASCADE,
        related_name="overrides",
    )
    user = models.ForeignKey(
        "accounts.CustomUser", on_delete=models.CASCADE,
        null=True, blank=True, related_name="assessment_overrides",
    )
    group = models.ForeignKey(
        "academic.CourseGroup", on_delete=models.CASCADE,
        null=True, blank=True, related_name="assessment_overrides",
    )
    open_at = models.DateTimeField(null=True, blank=True)
    close_at = models.DateTimeField(null=True, blank=True)
    due_date = models.DateTimeField(null=True, blank=True)
    time_limit_minutes = models.PositiveIntegerField(null=True, blank=True)
    max_attempts = models.PositiveIntegerField(null=True, blank=True)
    access_code = models.CharField(max_length=32, blank=True, default="")
    reason = models.TextField(blank=True)
    created_by = models.ForeignKey(
        "accounts.CustomUser", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="assessment_overrides_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["assessment", "id"]

    def clean(self):
        if not self.user_id and not self.group_id:
            raise ValidationError(
                {"user": "An override needs a user or a group."}
            )
        if self.user_id and self.group_id:
            raise ValidationError(
                {"group": "An override applies to a user or a group, not both."}
            )

    def __str__(self):
        target = self.user_id and f"user {self.user_id}" or f"group {self.group_id}"
        return f"Override {target} for assessment {self.assessment_id}"


class AssessmentAccessRule(models.Model):
    """Named access rule evaluated on attempt start."""

    RULE_TYPES = [
        ("date", "Date window"),
        ("time_limit", "Time limit"),
        ("attempts", "Attempt limit"),
        ("password", "Password / access code"),
        ("ip", "IP / subnet"),
        ("delay", "Delay between attempts"),
        ("browser", "Browser security"),
    ]

    assessment = models.ForeignKey(
        "assessment.Assessment", on_delete=models.CASCADE,
        related_name="access_rules",
    )
    rule_type = models.CharField(max_length=20, choices=RULE_TYPES)
    config = models.JSONField(default=dict, blank=True)
    enabled = models.BooleanField(default=True)
    reason = models.CharField(max_length=255, blank=True, default="")
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["assessment", "sort_order", "id"]

    def __str__(self):
        return f"{self.get_rule_type_display()} for assessment {self.assessment_id}"


class AssessmentAttemptSlot(models.Model):
    """Frozen question slot for one attempt, linked to its engine attempt."""

    attempt = models.ForeignKey(
        "assessment.AssessmentAttempt", on_delete=models.CASCADE,
        related_name="attempt_slots",
    )
    slot_number = models.PositiveIntegerField(default=1)
    page = models.PositiveIntegerField(default=1)
    question_version = models.ForeignKey(
        "assessment.QuestionVersion", on_delete=models.PROTECT,
        related_name="attempt_slots",
    )
    max_mark = models.DecimalField(max_digits=7, decimal_places=2, default=Decimal("1.00"))
    question_attempt = models.OneToOneField(
        "assessment.QuestionAttempt", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="quiz_slot",
    )
    sort_order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["attempt", "page", "sort_order", "slot_number"]
        unique_together = [("attempt", "slot_number")]

    def __str__(self):
        return f"Attempt {self.attempt_id} slot {self.slot_number}"


def _utcnow():
    return timezone.now()
