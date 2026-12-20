"""Phase 1 (Moodle spec): question bank entries and question engine models.

This module extends the existing versioned question bank without breaking the
legacy Question/QuestionVersion/ObjectiveAnswerKey flow.  Old rows can be
adopted through ``ensure_bank_entry``.
"""
from decimal import Decimal

from django.db import models
from django.utils import timezone


class QuestionBankEntry(models.Model):
    """Stable identity for a question across immutable versions."""

    STATUS_CHOICES = [
        ("draft", "Draft"),
        ("ready", "Ready"),
        ("hidden", "Hidden"),
    ]

    category = models.ForeignKey(
        "assessment.QuestionCategory", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="bank_entries",
    )
    idnumber = models.CharField(max_length=120, blank=True, default="")
    question = models.ForeignKey(
        "assessment.Question", on_delete=models.CASCADE,
        null=True, blank=True, related_name="bank_entries",
    )
    owner = models.ForeignKey(
        "accounts.CustomUser", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="question_bank_entries",
    )
    next_version = models.PositiveIntegerField(default=1)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="draft")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]
        indexes = [
            models.Index(fields=["category", "idnumber"]),
            models.Index(fields=["question"]),
            models.Index(fields=["status"]),
        ]

    def __str__(self):
        return self.idnumber or f"Bank entry #{self.pk}"

    def new_version(self, content=None, *, user=None, change_summary="",
                    question_type=None, branch=None):
        """Create a new draft QuestionVersion on this entry."""
        from assessment.models.question_bank import Question, QuestionVersion

        if self.question is None:
            if not question_type:
                raise ValueError("question_type is required when entry has no Question.")
            self.question = Question.objects.create(
                title=(content or {}).get("name", "Question")[:500],
                question_type=question_type,
                owner=user,
                status="draft",
            )
            self.save(update_fields=["question"])

        number = self.next_version
        version = QuestionVersion.objects.create(
            question=self.question,
            bank_entry=self,
            version_number=number,
            content=content if content is not None else {},
            status="draft",
            published_by=user,
            change_summary=change_summary,
        )
        self.next_version = number + 1
        self.save(update_fields=["next_version", "updated_at"])
        return version

    def publish_version(self, version, *, user=None):
        """Promote ``version`` to ready and hide other ready versions."""
        if version.bank_entry_id != self.pk:
            raise ValueError("Version does not belong to this bank entry.")
        self.versions.filter(status="ready").exclude(pk=version.pk).update(status="hidden")
        version.status = "ready"
        version.published_at = timezone.now()
        if user is not None:
            version.published_by = user
        version.save(update_fields=["status", "published_at", "published_by"])
        self.status = "ready"
        self.save(update_fields=["status", "updated_at"])
        if self.question is not None:
            self.question.current_version_number = version.version_number
            if self.question.status in ("draft", "review"):
                self.question.status = "published"
            self.question.save(update_fields=["current_version_number", "status"])
        return version


class QuestionAnswer(models.Model):
    """Answer row with fraction and feedback (Moodle-style)."""

    question_version = models.ForeignKey(
        "assessment.QuestionVersion", on_delete=models.CASCADE,
        related_name="answers",
    )
    answer = models.TextField(help_text="Answer text or option id.")
    answer_format = models.CharField(max_length=20, default="html")
    fraction = models.DecimalField(max_digits=7, decimal_places=4, default=Decimal("0"))
    feedback = models.TextField(blank=True)
    feedback_format = models.CharField(max_length=20, default="html")
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["question_version", "sort_order", "id"]

    def __str__(self):
        return f"{self.answer[:40]} ({self.fraction})"


class QuestionHint(models.Model):
    """Ordered hint for a question version."""

    question_version = models.ForeignKey(
        "assessment.QuestionVersion", on_delete=models.CASCADE,
        related_name="hints",
    )
    order = models.PositiveIntegerField(default=0)
    text = models.TextField()
    text_format = models.CharField(max_length=20, default="html")
    show_num_correct = models.BooleanField(default=False)
    clear_wrong = models.BooleanField(default=False)
    options = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["question_version", "order", "id"]

    def __str__(self):
        return f"Hint {self.order} for version #{self.question_version_id}"


class QuestionReference(models.Model):
    """A quiz slot reference to a bank entry at a specific or latest version."""

    VERSION_POLICIES = [
        ("specific", "Specific version"),
        ("latest", "Always latest ready version"),
    ]

    using_context_type = models.CharField(max_length=40, blank=True, default="")
    using_context_id = models.PositiveIntegerField(null=True, blank=True)
    component = models.CharField(max_length=120, blank=True, default="")
    area = models.CharField(max_length=120, blank=True, default="")
    item_id = models.PositiveIntegerField(null=True, blank=True)
    bank_entry = models.ForeignKey(
        QuestionBankEntry, on_delete=models.CASCADE, related_name="references",
    )
    version_policy = models.CharField(
        max_length=20, choices=VERSION_POLICIES, default="latest",
    )
    question_version = models.ForeignKey(
        "assessment.QuestionVersion", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="references",
    )
    sort_order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["sort_order", "id"]

    def resolve_version(self):
        if self.version_policy == "specific" and self.question_version_id:
            return self.question_version
        return self.bank_entry.versions.filter(status="ready").order_by(
            "-version_number",
        ).first() or self.bank_entry.versions.order_by("-version_number").first()


class QuestionSetReference(models.Model):
    """Random set reference: pick N questions matching a bank category filter."""

    using_context_type = models.CharField(max_length=40, blank=True, default="")
    using_context_id = models.PositiveIntegerField(null=True, blank=True)
    component = models.CharField(max_length=120, blank=True, default="")
    area = models.CharField(max_length=120, blank=True, default="")
    item_id = models.PositiveIntegerField(null=True, blank=True)
    source_category = models.ForeignKey(
        "assessment.QuestionCategory", on_delete=models.CASCADE,
        related_name="set_references",
    )
    filter_condition = models.JSONField(default=dict, blank=True)
    count = models.PositiveIntegerField(default=1)
    sort_order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["sort_order", "id"]

    def matching_entries(self):
        qs = QuestionBankEntry.objects.filter(
            category=self.source_category,
        ).select_related("question")
        condition = self.filter_condition or {}
        qtype = condition.get("question_type")
        if qtype:
            qs = qs.filter(question__question_type=qtype)
        difficulty = condition.get("difficulty")
        if difficulty:
            qs = qs.filter(question__difficulty=difficulty)
        tags = condition.get("tags")
        if tags:
            qs = qs.filter(question__categories__name__in=tags).distinct()
        return qs.exclude(status="hidden")


class QuestionUsage(models.Model):
    """Groups question attempts for one assessment attempt / context."""

    BEHAVIOURS = [
        ("deferredfeedback", "Deferred feedback"),
        ("immediatefeedback", "Immediate feedback"),
        ("adaptive", "Adaptive"),
        ("interactive", "Interactive"),
        ("manualgraded", "Manual graded"),
        ("informationitem", "Information item"),
    ]

    context_type = models.CharField(max_length=40, blank=True, default="")
    context_id = models.PositiveIntegerField(null=True, blank=True)
    component = models.CharField(max_length=120, blank=True, default="")
    behaviour = models.CharField(
        max_length=30, choices=BEHAVIOURS, default="deferredfeedback",
    )
    created_by = models.ForeignKey(
        "accounts.CustomUser", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="question_usages",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Usage #{self.pk} ({self.behaviour})"


class QuestionAttempt(models.Model):
    """One question slot attempt inside a usage."""

    STATE_CHOICES = [
        ("todo", "Not started"),
        ("inprogress", "In progress"),
        ("complete", "Complete"),
        ("gradedright", "Graded right"),
        ("gradedwrong", "Graded wrong"),
        ("gradedpartial", "Graded partially right"),
        ("needsgrading", "Needs grading"),
        ("finished", "Finished"),
        ("invalid", "Invalid"),
    ]

    usage = models.ForeignKey(
        QuestionUsage, on_delete=models.CASCADE, related_name="question_attempts",
    )
    slot = models.PositiveIntegerField(default=1)
    question_version = models.ForeignKey(
        "assessment.QuestionVersion", on_delete=models.PROTECT,
        related_name="engine_attempts",
    )
    variant = models.PositiveIntegerField(default=1)
    behaviour = models.CharField(
        max_length=30, choices=QuestionUsage.BEHAVIOURS,
        default="deferredfeedback",
    )
    max_mark = models.DecimalField(max_digits=7, decimal_places=2, default=Decimal("1.00"))
    min_fraction = models.DecimalField(max_digits=7, decimal_places=4, default=Decimal("0"))
    max_fraction = models.DecimalField(max_digits=7, decimal_places=4, default=Decimal("1"))
    flagged = models.BooleanField(default=False)
    current_state = models.CharField(
        max_length=20, choices=STATE_CHOICES, default="todo",
    )
    final_fraction = models.DecimalField(
        max_digits=7, decimal_places=4, null=True, blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["usage", "slot", "id"]
        unique_together = [("usage", "slot")]

    def __str__(self):
        return f"Attempt #{self.pk} slot {self.slot} ({self.current_state})"


class QuestionAttemptStep(models.Model):
    """Immutable step row.  Sequence numbers are unique per question attempt."""

    attempt = models.ForeignKey(
        QuestionAttempt, on_delete=models.CASCADE, related_name="steps",
    )
    sequence_number = models.PositiveIntegerField()
    state = models.CharField(max_length=40, default="todo")
    action = models.CharField(max_length=40, blank=True, default="")
    fraction = models.DecimalField(
        max_digits=7, decimal_places=4, null=True, blank=True,
    )
    user = models.ForeignKey(
        "accounts.CustomUser", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="question_attempt_steps",
    )
    time_created = models.DateTimeField(default=timezone.now)
    response = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["attempt", "sequence_number"]
        unique_together = [("attempt", "sequence_number")]
        indexes = [models.Index(fields=["attempt", "sequence_number"])]

    def __str__(self):
        return f"Step #{self.sequence_number} ({self.state})"


class QuestionAttemptStepData(models.Model):
    """Key/value data stored for a question attempt step."""

    step = models.ForeignKey(
        QuestionAttemptStep, on_delete=models.CASCADE, related_name="data",
    )
    name = models.CharField(max_length=120)
    value = models.TextField(blank=True, default="")

    class Meta:
        unique_together = [("step", "name")]
        ordering = ["step", "name"]

    def __str__(self):
        return f"{self.name}={self.value[:40]}"
