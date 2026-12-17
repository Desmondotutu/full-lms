"""
Goals / Outcomes alignment (Blackboard parity — T-BB-03, scope §2 G).

Instructors align content items and assessment components to goals from an
imported goal set. Course Goal Coverage shows covered/gap by curricular area;
Course Goal Performance shows averages per goal vs target (downloadable
PDF/CSV). CBTA competency mapping (aviation) is the extension of the same
alignment — the GoalSet can reference a CompetencyFramework.

Instructors align, they do not create goals.
"""

from django.conf import settings
from django.db import models


class GoalSet(models.Model):
    """A named collection of goals (e.g. 'ISO/regulatory', 'CBTA', 'Course')."""

    name = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    # Optional link to an aviation CompetencyFramework (aviation extension).
    competency_framework = models.ForeignKey(
        "aviation.CompetencyFramework",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="goal_sets",
    )
    institution = models.ForeignKey(
        "academic.Institution",
        on_delete=models.CASCADE,
        related_name="goal_sets",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="goal_sets_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "Goal set"

    def __str__(self):
        return self.name


class Goal(models.Model):
    """A single outcome goal within a GoalSet."""

    goal_set = models.ForeignKey(
        GoalSet,
        on_delete=models.CASCADE,
        related_name="goals",
    )
    code = models.CharField(max_length=60, blank=True)
    statement = models.TextField()
    # Curricular area for coverage reporting (e.g. "Knowledge", "Skills").
    area = models.CharField(max_length=120, blank=True)
    target_score = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=70,
        help_text="Target % for performance reporting (default 70).",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["goal_set", "code", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["goal_set", "code"],
                condition=~models.Q(code=""),
                name="uniq_goal_code_per_set",
            ),
        ]
        verbose_name = "Goal"

    def __str__(self):
        return f"{self.code or '—'} {self.statement[:40]}"


class ContentGoalAlignment(models.Model):
    """Align a content item to a goal (instructor-authored)."""

    goal = models.ForeignKey(
        Goal,
        on_delete=models.CASCADE,
        related_name="content_alignments",
    )
    content_item = models.ForeignKey(
        "academic.ContentItem",
        on_delete=models.CASCADE,
        related_name="goal_alignments",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="content_goal_alignments",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["goal", "content_item"],
                name="uniq_goal_content_item",
            ),
        ]
        verbose_name = "Content–goal alignment"


class AssessmentGoalAlignment(models.Model):
    """Align an assessment component to a goal (instructor-authored)."""

    goal = models.ForeignKey(
        Goal,
        on_delete=models.CASCADE,
        related_name="assessment_alignments",
    )
    component = models.ForeignKey(
        "academic.AssessmentComponent",
        on_delete=models.CASCADE,
        related_name="goal_alignments",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="assessment_goal_alignments",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["goal", "component"],
                name="uniq_goal_component",
            ),
        ]
        verbose_name = "Assessment–goal alignment"
