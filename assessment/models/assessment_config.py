"""
TG-3.2: Assessment Configuration

Assessment definitions with sections, question assignments, timing, navigation rules,
attempt rules, and accessibility accommodations.
"""
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone

from core.constants import DEFAULT_PASS_MARK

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
    # Gradebook column this assessment's scores feed (auto-created and
    # linked on save/grading; see assessment.services.gradebook_sync).
    grade_component = models.ForeignKey(
        "academic.AssessmentComponent", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="assessments",
    )
    title = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    instructions = models.TextField(
        blank=True,
        help_text="Shown to student before starting the assessment.",
    )

    # Sprint 27 — what this assesses (Blackboard mapping rows #1–2):
    # lets the gradebook and the instructor's desk filter flight and
    # simulator assessments from plain knowledge tests, and gives the
    # reports a category to group by.
    ASSIGNMENT_TYPE_CHOICES = [
        ("knowledge", "Knowledge Test"),
        ("flight_training", "Flight Training Assessment"),
        ("simulator_session", "Simulator Session Assessment"),
        ("briefing", "Briefing Assessment"),
        ("competency", "Competency Check"),
    ]
    assignment_type = models.CharField(
        max_length=20, choices=ASSIGNMENT_TYPE_CHOICES, default="knowledge",
        help_text="Gradebook category / what kind of work this assesses.",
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
        max_digits=5, decimal_places=2, default=DEFAULT_PASS_MARK,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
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
    # P1 (E18): the moment grades are released/posted. While this is
    # null, blind/parallel grading masks student identity in every
    # grading/results API; once set, staff holding the release
    # permission (gradebook.edit) see identities again. Deliberately
    # separate from show_results_after (student visibility): releasing
    # identities to staff is the instructor's explicit posting action,
    # not a side effect of a student seeing their own score.
    grades_released_at = models.DateTimeField(
        null=True, blank=True,
        help_text="When grades were released/posted. Until then, anonymous "
                  "grading masks student identity from graders.",
    )

    # P0c (Blackboard parity): a discussion thread on the test. Mutually
    # exclusive with anonymous grading (see clean()).
    class_conversations_enabled = models.BooleanField(
        default=False,
        help_text="Allow a class conversation thread on this test. Cannot "
                  "be combined with anonymous grading.",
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

    # Group assessment (Sprint 27, Mapping §15.1 row #5).
    #
    # Blackboard lets a group *assignment* be worked and submitted once by
    # the group, then grades every member from that one submission. Its
    # gap-list item is that the group version cannot use the quiz engine
    # at all. Here the whole attempt engine (timing, autosave, snapshot,
    # auto-grading, results) is reused: ``group_assignment`` simply makes
    # the attempt belong to a CourseGroup and be shared by its members.
    group_assignment = models.BooleanField(
        default=False,
        help_text="One shared attempt per course group; every member can "
                  "work it and every member gets the score.",
    )
    group_set = models.ForeignKey(
        "academic.GroupSet", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="group_assessments",
        help_text="Which set of groups works this assessment together "
                  "(required when group_assignment is on).",
    )
    group_max_attempts = models.PositiveSmallIntegerField(
        null=True, blank=True,
        help_text="Attempts allowed for the whole group. Null = use "
                  "max_attempts per member behaviour.",
    )

    # Phase 2 quiz parity settings (all defaults keep current behaviour).
    open_at = models.DateTimeField(null=True, blank=True)
    close_at = models.DateTimeField(null=True, blank=True)
    QUESTION_BEHAVIOUR_CHOICES = [
        ("deferredfeedback", "Deferred feedback"),
        ("immediatefeedback", "Immediate feedback"),
        ("adaptive", "Adaptive"),
        ("interactive", "Interactive"),
        ("manualgraded", "Manual graded"),
    ]
    question_behaviour = models.CharField(
        max_length=30, choices=QUESTION_BEHAVIOUR_CHOICES,
        default="deferredfeedback",
    )
    OVERDUE_HANDLING_CHOICES = [
        ("autosubmit", "Auto-submit when overdue"),
        ("graceperiod", "Allow grace period, then auto-submit"),
        ("abandon", "Auto-abandon when overdue"),
    ]
    overdue_handling = models.CharField(
        max_length=20, choices=OVERDUE_HANDLING_CHOICES, default="autosubmit",
    )
    overdue_grace_minutes = models.PositiveIntegerField(default=0)
    questions_per_page = models.PositiveSmallIntegerField(
        default=0, help_text="0 = use section page breaks or one page.",
    )
    review_options = models.JSONField(
        default=dict, blank=True,
        help_text="Review matrix: info type -> time window -> bool.",
    )
    decimal_places = models.PositiveSmallIntegerField(default=2)
    allow_redo = models.BooleanField(
        default=False, help_text="Allow retrying a question inside adaptive behaviours.",
    )
    attempt_on_last = models.BooleanField(
        default=False, help_text="Prefill a new attempt with the last attempt answers.",
    )
    GRADING_METHOD_CHOICES = [
        ("highest", "Highest attempt"),
        ("last", "Last attempt"),
        ("average", "Average of attempts"),
        ("first", "First attempt"),
    ]
    grading_method = models.CharField(
        max_length=20, choices=GRADING_METHOD_CHOICES, default="highest",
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

    def clean(self):
        """Group-assessment configuration must be coherent.

        A group attempt is meaningless without a set of groups to draw
        membership from, and the set has to belong to *this* offering —
        otherwise two courses could share an assessment and nobody would
        be able to say who was allowed in.
        """
        errors = {}
        if self.group_assignment and self.group_set_id is None:
            errors["group_set"] = (
                "A group assessment needs a group set to work from."
            )
        if (self.group_assignment and self.group_set_id
                and self.course_offering_id
                and self.group_set.offering_id != self.course_offering_id):
            errors["group_set"] = (
                "The group set must belong to the assessment's course offering."
            )
        if self.group_max_attempts is not None and not self.group_assignment:
            errors["group_max_attempts"] = (
                "group_max_attempts only applies to group assessments."
            )
        if self.class_conversations_enabled and self.anonymous_grading != "none":
            errors["class_conversations_enabled"] = (
                "Class conversations cannot be enabled while anonymous "
                "grading is on; turn one of them off."
            )
        if errors:
            raise ValidationError(errors)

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

    Sprint 27 (Mapping §15.3 rows #23–24) adds the two *aviation* reasons
    an accommodation exists: a restricted medical certificate and lapsed
    flight currency. They are validated against the pilot's actual
    credentials, so an accommodation recorded in the system is always
    traceable to the document that justifies it — which is what an
    auditor asks about when a candidate was given extra time.
    """

    ACCOMMODATION_TYPES = [
        ("extra_time_pct", "Extra Time (%)"),
        ("extra_time_fixed", "Extra Time (Fixed Minutes)"),
        ("separate_room", "Separate Room"),
        ("screen_reader", "Screen Reader Mode"),
        ("large_print", "Large Print"),
        ("color_blind", "Color-Blind Friendly Palette"),
        ("custom", "Custom"),
        # Aviation-specific (rows #23/#24).
        ("medical_certificate", "Medical Certificate Accommodation"),
        ("flight_currency", "Flight Currency Accommodation"),
    ]

    #: Types whose justification is an aviation credential.
    AVIATION_TYPES = ("medical_certificate", "flight_currency")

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

    #: The credential justifying an aviation accommodation. Typed loosely
    #: (any of licence / medical / type-rating id) because which of the
    #: three is the reason depends on the type; the serializer validates
    #: the pair. Kept as a plain integer rather than three nullable FKs so
    #: "why was this granted?" has one obvious column to read.
    credential_kind = models.CharField(
        max_length=20, blank=True,
        choices=[
            ("licence", "Licence"),
            ("medical", "Medical certificate"),
            ("type_rating", "Type rating"),
        ],
        help_text="Which aviation credential this accommodation rests on.",
    )
    credential_id = models.PositiveIntegerField(
        null=True, blank=True,
        help_text="Id of the credential record in its own table.",
    )
    credential_reference = models.CharField(
        max_length=80, blank=True,
        help_text="Human-readable credential reference for the audit trail "
                  "(e.g. certificate number), captured at grant time.",
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [("assessment", "student", "accommodation_type")]
        ordering = ["assessment", "student"]
        indexes = [
            models.Index(fields=["student", "accommodation_type"],
                         name="accom_student_type_idx"),
        ]

    def __str__(self):
        return f"{self.student} — {self.get_accommodation_type_display()} for {self.assessment.title}"

    def clean(self):
        """An accommodation citing a credential must actually cite one.

        Rows #23–24 exist so a granted accommodation is traceable: a
        medical or currency accommodation with no credential reference
        is an assertion the system cannot substantiate, so it is
        rejected rather than stored.
        """
        if self.accommodation_type not in self.AVIATION_TYPES:
            return
        if not self.credential_kind or not self.credential_id:
            raise ValidationError({
                "credential_id": (
                    "A medical or currency accommodation must reference "
                    "the credential that justifies it."
                ),
            })
        expected = {
            "medical_certificate": "medical",
            "flight_currency": ("licence", "type_rating"),
        }[self.accommodation_type]
        allowed = (expected,) if isinstance(expected, str) else expected
        if self.credential_kind not in allowed:
            raise ValidationError({
                "credential_kind": (
                    f"A {self.get_accommodation_type_display()} must cite "
                    f"one of: {', '.join(allowed)}."
                ),
            })

    @property
    def is_aviation(self) -> bool:
        return self.accommodation_type in self.AVIATION_TYPES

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
