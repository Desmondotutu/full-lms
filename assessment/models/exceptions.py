"""
Assessment exceptions — per-student overrides on a specific assessment.

Blackboard Learn Ultra parity Phase B (docs/compare/blackboard-gap-analysis.md
row #61): gradebook "exceptions" let instructors grant individual students
extra attempts, an earlier results-release time, or a personal
results-hide time — without changing the assessment for the whole class.

Precedence for results visibility:
    exception.show_results_at  beats  assessment.show_results_after
    exception.hide_results_at  hides results from that time onwards
"""

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


class AssessmentException(models.Model):
    """An instructor-granted exception for one student on one assessment."""

    assessment = models.ForeignKey(
        "assessment.Assessment",
        on_delete=models.CASCADE,
        related_name="exceptions",
    )
    student = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="assessment_exceptions",
        limit_choices_to={"role": "student"},
    )
    extra_attempts = models.PositiveIntegerField(
        default=0,
        help_text="Additional attempts granted on top of max_attempts.",
    )
    show_results_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Release results to this student at this time "
        "(overrides assessment.show_results_after).",
    )
    hide_results_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Hide results from this student at this time.",
    )
    reason = models.CharField(max_length=255, blank=True)
    granted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="assessment_exceptions_granted",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["assessment", "student__last_name"]
        unique_together = [("assessment", "student")]

    def __str__(self):
        bits = []
        if self.extra_attempts:
            bits.append(f"+{self.extra_attempts} attempts")
        if self.show_results_at:
            bits.append(f"show@{self.show_results_at:%Y-%m-%d %H:%M}")
        if self.hide_results_at:
            bits.append(f"hide@{self.hide_results_at:%Y-%m-%d %H:%M}")
        return f"{self.student} — {self.assessment}: {', '.join(bits) or 'no-op'}"

    def clean(self):
        if (
            self.extra_attempts == 0
            and self.show_results_at is None
            and self.hide_results_at is None
        ):
            raise ValidationError(
                "An exception must grant something: extra_attempts, "
                "show_results_at, or hide_results_at."
            )
        if (
            self.show_results_at
            and self.hide_results_at
            and self.show_results_at >= self.hide_results_at
        ):
            raise ValidationError("show_results_at must be earlier than hide_results_at.")
