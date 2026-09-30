"""
Content delivery models — conditional availability & progress tracking.

Parity with Blackboard Learn Ultra (see docs/compare/blackboard-gap-analysis.md,
matrix rows #16, #21, #48, #49):

- ContentAvailabilityRule: per-item conditional release rules
  (date / performance / sequence / user / group).
- ContentProgress: per-enrollment progress state for each content item
  (started / completed) powering learner checklists and instructor
  progress reports.

Date-based release windows live directly on CourseModule / ContentItem
(release_at / hide_at); the rule model covers the conditional cases.
"""
from django.conf import settings
from django.db import models


class ContentAvailabilityRule(models.Model):
    """
    A conditional-release rule attached to a ContentItem.

    Rule types (Blackboard "Release conditions"):
      - date:        release_at / hide_at override on top of item windows
      - performance: min/max score on an assessment component
                     (component resolved by name or activity_reference
                     within the module's course offerings)
      - sequence:    prerequisite ContentItem must be completed first
      - user:        visible only to the listed user ids
      - group:       visible only to listed group ids (Phase C course
                     groups; until then non-empty group rules lock items)

    All rules must be satisfied for a student to see the item; staff
    (instructor / tenant_admin / teaching staff) bypass every rule.
    """

    RULE_TYPE_CHOICES = [
        ("date", "Date / time window"),
        ("performance", "Performance (score on an assessment)"),
        ("sequence", "Sequence (complete another item first)"),
        ("user", "Specific users"),
        ("group", "Course groups"),
    ]

    content_item = models.ForeignKey(
        "academic.ContentItem", on_delete=models.CASCADE,
        related_name="availability_rules",
    )
    rule_type = models.CharField(max_length=20, choices=RULE_TYPE_CHOICES)
    params = models.JSONField(
        default=dict,
        help_text=(
            "Rule parameters. date: {release_at, hide_at}; "
            "performance: {component: name-or-activity_ref, min_score, max_score}; "
            "sequence: {prerequisite_item_id}; "
            "user: {user_ids: [...]}; group: {group_ids: [...]}"
        ),
    )
    description = models.CharField(
        max_length=255, blank=True,
        help_text="Human-readable explanation shown to students when locked.",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="availability_rules_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["content_item", "id"]
        indexes = [models.Index(fields=["content_item", "rule_type"])]

    def __str__(self):
        return f"{self.content_item} — {self.get_rule_type_display()}: {self.description or self.params}"

    def clean(self):
        from django.core.exceptions import ValidationError

        errors = {}
        rule_type = self.rule_type
        params = self.params or {}

        if rule_type == "performance":
            if not (params.get("component") or params.get("activity_reference")):
                errors["params"] = "performance rules require a 'component' (name or activity_reference)."
            for key in ("min_score", "max_score"):
                if key in params and params[key] is not None:
                    try:
                        float(params[key])
                    except (TypeError, ValueError):
                        errors.setdefault("params", f"'{key}' must be numeric.")
        elif rule_type == "sequence":
            prereq = params.get("prerequisite_item_id")
            if not prereq:
                errors["params"] = "sequence rules require 'prerequisite_item_id'."
            elif prereq == self.content_item_id:
                errors["params"] = "An item cannot be its own prerequisite."
        elif rule_type == "user":
            if not params.get("user_ids"):
                errors["params"] = "user rules require a non-empty 'user_ids' list."
        elif rule_type == "group":
            if not params.get("group_ids"):
                errors["params"] = "group rules require a non-empty 'group_ids' list."
        elif rule_type == "date":
            if not (params.get("release_at") or params.get("hide_at")):
                errors["params"] = "date rules require 'release_at' and/or 'hide_at' (ISO datetimes)."

        if errors:
            raise ValidationError(errors)


class ContentProgress(models.Model):
    """
    A student's progress state on one content item, scoped to their
    enrollment in the offering that delivers the module's course.

    Blackboard parity: per-item started/completed tracking that drives
    learner checklists, instructor progress reports, and (Phase B)
    bulk-messaging of non-starters.
    """

    enrollment = models.ForeignKey(
        "academic.Enrollment", on_delete=models.CASCADE,
        related_name="content_progress",
    )
    content_item = models.ForeignKey(
        "academic.ContentItem", on_delete=models.CASCADE,
        related_name="progress_records",
    )
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("enrollment", "content_item")]
        ordering = ["enrollment", "content_item__module__order", "content_item__order"]
        indexes = [
            models.Index(fields=["enrollment", "completed_at"]),
        ]

    def __str__(self):
        if self.completed_at:
            state = "completed"
        elif self.started_at:
            state = "started"
        else:
            state = "empty"
        return f"{self.enrollment} — {self.content_item}: {state}"

    @property
    def status(self) -> str:
        if self.completed_at:
            return "completed"
        if self.started_at:
            return "started"
        return "not_started"
