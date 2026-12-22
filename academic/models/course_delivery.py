"""
Course delivery models — Moodle-style sections, unified activity placement,
availability trees, and activity/course completion.

Phase 0 of docs/11-moodle-study/08-aviato-gap-analysis-and-spec.md.

Design choices:
- CourseSection belongs to Course, like the existing CourseModule tree. It is
  shared by all offerings of that course.
- Activity is the unified placement row. Existing ContentItem and Assessment
  rows keep their own models and APIs; each is linked one-to-one to one
  Activity placement.
- AvailabilityNode stores a boolean tree (AND/OR groups) for sections,
  activities or content items. The legacy ContentAvailabilityRule table and
  API stay unchanged and still apply to content items.
- Completion models cover per-activity rules/states and course completion
  criteria. ContentProgress and its endpoints stay unchanged.
"""
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone


class CourseSection(models.Model):
    """A section (topic/week) inside a course."""

    course = models.ForeignKey(
        "academic.Course", on_delete=models.CASCADE, related_name="sections",
    )
    title = models.CharField(max_length=255)
    summary = models.TextField(blank=True)
    order = models.PositiveIntegerField(default=0)
    is_visible = models.BooleanField(default=True)
    is_highlighted = models.BooleanField(default=False)
    # Reserved for a format subsection or other owner component (Moodle
    # course_sections.component/itemid).
    format_component = models.CharField(max_length=100, blank=True)
    format_item_id = models.PositiveIntegerField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["course", "order", "id"]
        indexes = [
            models.Index(fields=["course", "order"]),
        ]

    def __str__(self):
        return f"{self.course.code} — {self.title}"


class Activity(models.Model):
    """Unified placement of one learning item in a course section."""

    ACTIVITY_TYPE_CHOICES = [
        ("content_item", "Content Item"),
        ("assessment", "Assessment"),
        ("page", "Page"),
        ("book", "Book"),
        ("lesson", "Lesson"),
        ("assignment", "Assignment"),
        ("choice", "Choice"),
        ("feedback", "Feedback"),
        ("folder", "Folder"),
        ("label", "Label"),
        ("url", "URL"),
        ("subsection", "Subsection"),
        ("other", "Other"),
    ]
    GROUP_MODE_CHOICES = [
        ("none", "No groups"),
        ("separate", "Separate groups"),
        ("visible", "Visible groups"),
    ]
    COMPLETION_MODE_CHOICES = [
        ("none", "No completion tracking"),
        ("manual", "Manual"),
        ("auto", "Automatic"),
    ]

    course = models.ForeignKey(
        "academic.Course", on_delete=models.CASCADE, related_name="activities",
    )
    section = models.ForeignKey(
        CourseSection, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="activities",
    )
    activity_type = models.CharField(
        max_length=20, choices=ACTIVITY_TYPE_CHOICES, default="content_item",
    )
    title = models.CharField(max_length=255, blank=True)

    content_item = models.OneToOneField(
        "academic.ContentItem", on_delete=models.CASCADE, null=True, blank=True,
        related_name="activity_placement",
    )
    assessment = models.OneToOneField(
        "assessment.Assessment", on_delete=models.CASCADE, null=True, blank=True,
        related_name="activity_placement",
    )
    assignment = models.OneToOneField(
        "academic.Assignment", on_delete=models.CASCADE, null=True, blank=True,
        related_name="activity_placement",
    )
    lesson = models.OneToOneField(
        "academic.Lesson", on_delete=models.CASCADE, null=True, blank=True,
        related_name="activity_placement",
    )
    choice = models.OneToOneField(
        "academic.Choice", on_delete=models.CASCADE, null=True, blank=True,
        related_name="activity_placement",
    )
    feedback = models.OneToOneField(
        "academic.Feedback", on_delete=models.CASCADE, null=True, blank=True,
        related_name="activity_placement",
    )
    page = models.OneToOneField(
        "academic.CoursePage", on_delete=models.CASCADE, null=True, blank=True,
        related_name="activity_placement",
    )
    label = models.OneToOneField(
        "academic.CourseLabel", on_delete=models.CASCADE, null=True, blank=True,
        related_name="activity_placement",
    )
    folder = models.OneToOneField(
        "academic.CourseFolder", on_delete=models.CASCADE, null=True, blank=True,
        related_name="activity_placement",
    )
    book = models.OneToOneField(
        "academic.CourseBook", on_delete=models.CASCADE, null=True, blank=True,
        related_name="activity_placement",
    )
    # A subsection activity points at the section it groups.
    subsection_section = models.ForeignKey(
        CourseSection, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="subsection_activities",
    )

    order = models.PositiveIntegerField(default=0)
    indent = models.PositiveSmallIntegerField(default=0)
    is_visible = models.BooleanField(default=True)
    visible_on_course_page = models.BooleanField(default=True)
    idnumber = models.CharField(max_length=100, blank=True)

    group_mode = models.CharField(
        max_length=20, choices=GROUP_MODE_CHOICES, default="none",
    )
    group_set = models.ForeignKey(
        "academic.GroupSet", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="activities",
    )
    completion_mode = models.CharField(
        max_length=20, choices=COMPLETION_MODE_CHOICES, default="none",
    )
    # Optional date window in addition to the availability tree.
    release_at = models.DateTimeField(null=True, blank=True)
    hide_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["section_id", "order", "id"]
        indexes = [
            models.Index(fields=["course", "section", "order"]),
            models.Index(fields=["group_set"]),
        ]

    def __str__(self):
        return self.title or f"{self.activity_type} #{self.pk}"

    def clean(self):
        errors = {}
        targets = [
            "content_item" if self.content_item_id else None,
            "assessment" if self.assessment_id else None,
            "assignment" if self.assignment_id else None,
            "lesson" if self.lesson_id else None,
            "choice" if self.choice_id else None,
            "feedback" if self.feedback_id else None,
            "page" if self.page_id else None,
            "label" if self.label_id else None,
            "folder" if self.folder_id else None,
            "book" if self.book_id else None,
        ]
        set_targets = [t for t in targets if t]
        if len(set_targets) > 1:
            errors["activity_type"] = (
                "An activity placement links one activity target only."
            )
        if self.activity_type == "subsection":
            if not self.subsection_section_id:
                errors["subsection_section"] = (
                    "A subsection activity needs a target section."
                )
            elif self.subsection_section_id == self.section_id:
                errors["subsection_section"] = (
                    "A subsection cannot link to its own section."
                )
            elif self.course_id and self.subsection_section.course_id != self.course_id:
                errors["subsection_section"] = (
                    "The subsection target must belong to the same course."
                )
        if self.section_id and self.course_id:
            if self.section.course_id != self.course_id:
                errors["section"] = "The section must belong to the same course."
        if self.group_set_id and self.course_id:
            if self.group_set.offering.course_id != self.course_id:
                errors["group_set"] = (
                    "The group set must belong to an offering of this course."
                )
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.content_item_id and not self.course_id:
            self.course = self.content_item.module.course
        if self.assessment_id and not self.course_id:
            self.course = self.assessment.course_offering.course
        if self.assignment_id and not self.course_id:
            self.course = self.assignment.offering.course
        if self.lesson_id and not self.course_id:
            self.course = self.lesson.offering.course
        if self.choice_id and not self.course_id:
            self.course = self.choice.offering.course
        if self.feedback_id and not self.course_id:
            self.course = self.feedback.offering.course
        for field in ("page", "label", "folder", "book"):
            target = getattr(self, field)
            if target is not None and target.course_id:
                if not self.course_id:
                    self.course_id = target.course_id
                if self.activity_type == field and not self.title:
                    self.title = str(target)
        if self.content_item_id and self.activity_type == "content_item":
            if not self.title:
                self.title = self.content_item.title
        if self.assessment_id and self.activity_type == "assessment":
            if not self.title:
                self.title = self.assessment.title
        if self.assignment_id and self.activity_type == "assignment":
            if not self.title:
                self.title = self.assignment.title
        if self.lesson_id and self.activity_type == "lesson":
            if not self.title:
                self.title = self.lesson.title
        if self.choice_id and self.activity_type == "choice":
            if not self.title:
                self.title = self.choice.title
        if self.feedback_id and self.activity_type == "feedback":
            if not self.title:
                self.title = self.feedback.title
        super().save(*args, **kwargs)


class AvailabilityNode(models.Model):
    """
    One node in an availability tree.

    Root nodes carry owner_type/owner_id and parent=None. Child nodes carry
    parent and leave owner blank; every node in one tree applies to the same
    owner. Group nodes combine children with AND or OR. Condition nodes hold
    one rule. A node can be negated.
    """

    OWNER_TYPE_CHOICES = [
        ("section", "Course section"),
        ("activity", "Activity"),
        ("content_item", "Content item"),
    ]
    NODE_TYPE_CHOICES = [
        ("group", "Group (AND/OR)"),
        ("condition", "Condition"),
    ]
    OPERATOR_CHOICES = [
        ("and", "All must be satisfied (AND)"),
        ("or", "Any may be satisfied (OR)"),
    ]
    CONDITION_TYPE_CHOICES = [
        ("date", "Date / time window"),
        ("completion", "Completion of another activity"),
        ("grade", "Grade or assessment performance"),
        ("performance", "Performance (legacy alias)"),
        ("group", "Course groups"),
        ("grouping", "Grouping / group set"),
        ("user", "Specific users"),
        ("role", "Role"),
        ("profile", "User profile field"),
        ("sequence", "Sequence (legacy content prerequisite)"),
        ("certificate", "Certificate held"),
        ("regulatory", "Regulatory credential in date"),
    ]

    owner_type = models.CharField(
        max_length=20, choices=OWNER_TYPE_CHOICES, blank=True,
    )
    owner_id = models.PositiveIntegerField(null=True, blank=True)
    parent = models.ForeignKey(
        "self", on_delete=models.CASCADE, null=True, blank=True,
        related_name="children",
    )
    node_type = models.CharField(
        max_length=20, choices=NODE_TYPE_CHOICES, default="condition",
    )
    operator = models.CharField(
        max_length=5, choices=OPERATOR_CHOICES, default="and",
    )
    condition_type = models.CharField(
        max_length=20, choices=CONDITION_TYPE_CHOICES, blank=True,
    )
    params = models.JSONField(default=dict, blank=True)
    negate = models.BooleanField(default=False)
    order = models.PositiveSmallIntegerField(default=0)
    description = models.CharField(max_length=255, blank=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
        blank=True, related_name="availability_nodes_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["order", "id"]
        indexes = [
            models.Index(fields=["owner_type", "owner_id"]),
            models.Index(fields=["parent", "order"]),
        ]

    def __str__(self):
        if self.node_type == "group":
            return f"Group {self.operator.upper()} #{self.pk}"
        return f"{self.condition_type or 'condition'} #{self.pk}"

    def clean(self):
        errors = {}
        if self.parent_id:
            if (self.owner_type != self.parent.owner_type
                    or self.owner_id != self.parent.owner_id):
                errors["owner_type"] = (
                    "Child nodes must inherit the parent's owner."
                )
        elif not self.owner_type or not self.owner_id:
            errors["owner_type"] = (
                "A root node needs owner_type and owner_id."
            )
        if self.node_type == "group":
            if self.condition_type:
                errors["condition_type"] = "A group node has no condition type."
        else:
            if not self.condition_type:
                errors["condition_type"] = "A condition node needs a condition type."
            else:
                errors.update(self._validate_params())
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.parent_id and not self.owner_type and not self.owner_id:
            self.owner_type = self.parent.owner_type
            self.owner_id = self.parent.owner_id
        super().save(*args, **kwargs)

    def _validate_params(self):
        errors = {}
        params = self.params or {}
        ctype = self.condition_type
        if ctype == "date":
            if not (params.get("release_at") or params.get("hide_at")):
                errors["params"] = "Date conditions need release_at and/or hide_at."
        elif ctype == "completion":
            if not (params.get("activity_id") or params.get("content_item_id")):
                errors["params"] = (
                    "Completion conditions need activity_id or content_item_id."
                )
        elif ctype in ("grade", "performance"):
            if not (
                params.get("component") or params.get("activity_reference")
                or params.get("min_score") is not None
                or params.get("max_score") is not None
            ):
                errors["params"] = (
                    "Grade conditions need a component or a score range."
                )
        elif ctype == "group":
            if not params.get("group_ids"):
                errors["params"] = "Group conditions need group_ids."
        elif ctype == "grouping":
            if not params.get("group_set_id"):
                errors["params"] = "Grouping conditions need group_set_id."
        elif ctype == "user":
            if not params.get("user_ids"):
                errors["params"] = "User conditions need user_ids."
        elif ctype == "role":
            if not params.get("role"):
                errors["params"] = "Role conditions need role."
        elif ctype == "profile":
            if not params.get("field") or "value" not in params:
                errors["params"] = "Profile conditions need field and value."
        elif ctype == "sequence":
            if not params.get("prerequisite_item_id"):
                errors["params"] = "Sequence conditions need prerequisite_item_id."
        elif ctype == "certificate":
            if not (params.get("certificate_number") or params.get("course_code")):
                errors["params"] = (
                    "Certificate conditions need certificate_number or course_code."
                )
        elif ctype == "regulatory":
            allowed = {
                "medical", "licence", "type_rating", "proficiency_check",
            }
            if params.get("credential", "medical") not in allowed:
                errors["params"] = (
                    "credential must be one of: " + ", ".join(sorted(allowed))
                )
        return errors


class ActivityCompletionRule(models.Model):
    """Completion configuration for one activity placement."""

    MODE_CHOICES = [
        ("none", "No completion tracking"),
        ("manual", "Manual"),
        ("auto", "Automatic"),
    ]

    activity = models.OneToOneField(
        Activity, on_delete=models.CASCADE, related_name="completion_rule",
    )
    mode = models.CharField(max_length=10, choices=MODE_CHOICES, default="manual")
    require_view = models.BooleanField(default=False)
    require_grade = models.BooleanField(default=False)
    require_pass_grade = models.BooleanField(default=False)
    require_submit = models.BooleanField(default=False)
    require_attempts_exhausted = models.BooleanField(default=False)
    min_attempts = models.PositiveIntegerField(default=0)
    min_time_seconds = models.PositiveIntegerField(default=0)
    require_end_reached = models.BooleanField(default=False)
    expected_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Completion rule for {self.activity} ({self.mode})"


class ActivityCompletion(models.Model):
    """One user's completion state for one activity placement."""

    STATE_CHOICES = [
        ("incomplete", "Incomplete"),
        ("complete", "Complete"),
        ("complete_pass", "Complete — passed"),
        ("complete_fail", "Complete — failed"),
    ]

    activity = models.ForeignKey(
        Activity, on_delete=models.CASCADE, related_name="completions",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name="activity_completions",
    )
    state = models.CharField(
        max_length=20, choices=STATE_CHOICES, default="incomplete",
    )
    viewed_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    time_spent_seconds = models.PositiveIntegerField(default=0)
    source = models.CharField(max_length=50, blank=True)
    override_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
        blank=True, related_name="activity_completions_overridden",
    )
    override_reason = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("activity", "user")]
        ordering = ["activity", "user"]
        indexes = [
            models.Index(fields=["user", "state"]),
        ]

    def __str__(self):
        return f"{self.user} — {self.activity}: {self.state}"

    @property
    def is_complete(self) -> bool:
        return self.state in ("complete", "complete_pass", "complete_fail")

    @property
    def is_passed(self) -> bool:
        return self.state == "complete_pass"


class CourseCompletionSettings(models.Model):
    """Course-level completion switch and aggregation."""

    AGGREGATION_CHOICES = [
        ("all", "All criteria"),
        ("any", "Any criterion"),
        ("fraction", "Fraction of criteria"),
    ]

    course = models.OneToOneField(
        "academic.Course", on_delete=models.CASCADE,
        related_name="completion_settings",
    )
    enabled = models.BooleanField(default=False)
    aggregation_method = models.CharField(
        max_length=10, choices=AGGREGATION_CHOICES, default="all",
    )
    aggregation_value = models.DecimalField(
        max_digits=5, decimal_places=4, default=1,
        help_text="Required fraction when aggregation_method is 'fraction'.",
    )
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Completion settings for {self.course}"


class CourseCompletionCriteria(models.Model):
    """One criterion a student must meet for course completion."""

    CRITERIA_TYPE_CHOICES = [
        ("activity", "Activity completion"),
        ("grade", "Course grade"),
        ("date", "Date reached"),
        ("duration", "Duration after enrolment"),
        ("role", "Role held"),
        ("self", "Self completion"),
        ("unenrol", "Unenrolment"),
        ("prerequisite", "Prerequisite course completed"),
    ]

    course = models.ForeignKey(
        "academic.Course", on_delete=models.CASCADE,
        related_name="completion_criteria",
    )
    criteria_type = models.CharField(max_length=20, choices=CRITERIA_TYPE_CHOICES)
    params = models.JSONField(default=dict, blank=True)
    is_active = models.BooleanField(default=True)
    order = models.PositiveSmallIntegerField(default=0)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["course", "order", "id"]
        verbose_name_plural = "Course completion criteria"

    def __str__(self):
        return f"{self.course} — {self.criteria_type} #{self.pk}"

    def clean(self):
        errors = {}
        params = self.params or {}
        ctype = self.criteria_type
        if ctype == "activity":
            if not params.get("activity_ids"):
                errors["params"] = "Activity criteria need activity_ids."
        elif ctype == "grade":
            if params.get("min_grade") is None and params.get("min_percentage") is None:
                errors["params"] = "Grade criteria need min_grade or min_percentage."
        elif ctype == "date":
            if not params.get("date"):
                errors["params"] = "Date criteria need date."
        elif ctype == "duration":
            if params.get("days") is None:
                errors["params"] = "Duration criteria need days."
        elif ctype == "role":
            if not params.get("role"):
                errors["params"] = "Role criteria need role."
        elif ctype == "prerequisite":
            if not params.get("course_id"):
                errors["params"] = "Prerequisite criteria need course_id."
        if errors:
            raise ValidationError(errors)


class CourseCompletion(models.Model):
    """One user's course completion state and criteria snapshot."""

    STATUS_CHOICES = [
        ("incomplete", "Incomplete"),
        ("complete", "Complete"),
    ]

    course = models.ForeignKey(
        "academic.Course", on_delete=models.CASCADE,
        related_name="completions",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name="course_completions",
    )
    status = models.CharField(
        max_length=20, choices=STATUS_CHOICES, default="incomplete",
    )
    criteria_status = models.JSONField(default=dict, blank=True)
    time_enrolled = models.DateTimeField(null=True, blank=True)
    time_started = models.DateTimeField(null=True, blank=True)
    time_completed = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("course", "user")]
        ordering = ["course", "user"]
        indexes = [
            models.Index(fields=["user", "status"]),
        ]

    def __str__(self):
        return f"{self.user} — {self.course}: {self.status}"

    def mark_completed(self):
        if self.status != "complete":
            self.status = "complete"
            self.time_completed = timezone.now()
