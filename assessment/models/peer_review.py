"""
Peer review models (Blackboard parity row #32).

When an assessment enables peer review, the instructor distributes
submitted attempts among the students; each reviewer scores their
assigned attempts (optionally against a rubric) without seeing other
reviews, and the reviewee's identity is hidden from the reviewer.
"""

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


class PeerReview(models.Model):
    """One student's review of one classmate's submitted attempt."""

    STATUS_CHOICES = [
        ("pending", "Pending"),
        ("in_progress", "In Progress"),
        ("submitted", "Submitted"),
    ]

    assessment = models.ForeignKey(
        "assessment.Assessment",
        on_delete=models.CASCADE,
        related_name="peer_reviews",
    )
    reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="peer_reviews_assigned",
        limit_choices_to={"role": "student"},
    )
    reviewee_attempt = models.ForeignKey(
        "assessment.AssessmentAttempt",
        on_delete=models.CASCADE,
        related_name="peer_reviews_received",
    )
    rubric = models.ForeignKey(
        "assessment.Rubric",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="peer_reviews",
    )
    status = models.CharField(max_length=15, choices=STATUS_CHOICES, default="pending")
    score = models.DecimalField(
        max_digits=7,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Overall score the reviewer awards (out of attempt total).",
    )
    rubric_scores = models.JSONField(
        default=dict,
        blank=True,
        help_text="Mapping of rubric criterion_id → score.",
    )
    comments = models.TextField(blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["assessment", "reviewer__last_name"]
        unique_together = [("reviewer", "reviewee_attempt")]

    def __str__(self):
        return f"PeerReview #{self.id} ({self.status})"

    def clean(self):
        if (
            self.reviewer_id
            and self.reviewee_attempt_id
            and self.reviewee_attempt.student_id == self.reviewer_id
        ):
            raise ValidationError("A student cannot review their own attempt.")

    def clean_fields(self, exclude=None):
        super().clean_fields(exclude)
        # clean() needs FK ids resolved; run after fetch in service layer too
