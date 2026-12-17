"""
Course achievements — the badge catalogue and the awards it produces.

The Achievements tab (INSTRUCTOR-COURSE-VIEW-SPEC §1.3) is instructor-only in
the tab bar, but the capability is not instructor-only in *shape*: an
achievement is a promise to the learner ("complete the course content and you
earn this"), so the catalogue is readable by every member of the course and the
award is visible to the learner who earned it. What staff get is authoring and
the roster of recipients.

Two tables, because the criterion and the fact of earning it are different
records:

* :class:`Achievement` — an offering-scoped criterion: attendance at or above
  a rate, the course content completed, an overall grade at or above a score.
  Criteria are a closed set (:class:`Achievement.Criterion`) so an award can
  always be *recomputed* from existing data rather than being a statement the
  platform cannot check. A free-text rule would be a badge nobody can verify.
* :class:`AchievementAward` — one learner meeting one criterion, with the
  figures that satisfied it in ``evidence`` (so an award can be explained a
  year later, when the attendance policy has changed).

**Awards made by the platform are kept current; awards made by a person are
not touched.** Re-evaluating rewrites automatic awards — a "perfect
attendance" badge that survives the session the student then missed is wrong —
but a manual award (`awarded_by` set) is a human decision and is never revoked
by a recalculation. Revoking is soft (``revoked_at``), so the row remains as
history rather than disappearing.
"""

from __future__ import annotations

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


class Achievement(models.Model):
    """One criterion a course awards to its learners."""

    class Criterion(models.TextChoices):
        ATTENDANCE_RATE = "attendance_rate", "Attendance at or above"
        PERFECT_ATTENDANCE = "perfect_attendance", "Perfect attendance"
        CONTENT_COMPLETION = "content_completion", "Course content completed at or above"
        COURSE_COMPLETED = "course_completed", "Course content fully completed"
        GRADE_AVERAGE = "grade_average", "Overall grade at or above"
        GRADE_PUBLISHED = "grade_published", "Overall grade published"

    #: Criteria that read a percentage threshold out of ``threshold``.
    THRESHOLD_CRITERIA = (
        Criterion.ATTENDANCE_RATE,
        Criterion.CONTENT_COMPLETION,
        Criterion.GRADE_AVERAGE,
    )

    #: Icon names the UI knows how to draw. Deliberately a small fixed set —
    #: an unknown name would render as a blank badge.
    ICONS = ("star", "medal", "trophy", "check", "clock", "chart", "award")

    offering = models.ForeignKey(
        "academic.CourseOffering",
        on_delete=models.CASCADE,
        related_name="achievements",
    )
    code = models.SlugField(
        max_length=64,
        help_text="Stable identifier, unique within the offering (used by exports).",
    )
    name = models.CharField(max_length=120)
    description = models.TextField(blank=True)
    criterion = models.CharField(
        max_length=32,
        choices=Criterion.choices,
        default=Criterion.ATTENDANCE_RATE,
    )
    threshold = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
        help_text=(
            "Percentage the criterion must reach, for the criteria that read "
            "one. Blank for criteria that are a state rather than a rate "
            "(perfect attendance, content fully completed, grade published)."
        ),
    )
    points = models.PositiveSmallIntegerField(
        default=0,
        help_text="Weight of this achievement, for a future total.",
    )
    icon = models.CharField(max_length=16, choices=[(i, i) for i in ICONS], default="star")
    is_active = models.BooleanField(
        default=True,
        help_text=(
            "Inactive achievements stay in the catalogue for the awards already "
            "made against them but are no longer granted or shown as goals."
        ),
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="achievements_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "academic_achievements"
        ordering = ["offering", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=["offering", "code"],
                name="academic_achievement_offering_code",
            ),
        ]

    def __str__(self):
        return f"{self.code} ({self.get_criterion_display()})"

    def clean(self):
        """A rate without a number, or a state with one, is a badge that lies.

        Validated here rather than only in the serializer so the admin site,
        a management command and the API all refuse the same shapes.
        """
        needs_threshold = self.criterion in self.THRESHOLD_CRITERIA
        if needs_threshold and self.threshold is None:
            raise ValidationError(
                {
                    "threshold": f"A {self.get_criterion_display().lower()} "
                    "criterion needs a percentage threshold."
                }
            )
        if not needs_threshold and self.threshold is not None:
            raise ValidationError(
                {
                    "threshold": f"{self.get_criterion_display()} is not a rate, "
                    "so it takes no threshold."
                }
            )
        if self.threshold is not None and not (0 <= self.threshold <= 100):
            raise ValidationError({"threshold": "A threshold is a percentage between 0 and 100."})


class AchievementAward(models.Model):
    """One learner meeting one criterion, with the figures that satisfied it."""

    achievement = models.ForeignKey(
        Achievement,
        on_delete=models.CASCADE,
        related_name="awards",
    )
    student = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="achievement_awards",
    )
    awarded_at = models.DateTimeField(auto_now_add=True)
    evidence = models.JSONField(
        default=dict,
        blank=True,
        help_text=(
            "The figures that satisfied the criterion at award time "
            "(e.g. attendance_ratio, threshold). A policy change must not "
            "make an old award unexplainable."
        ),
    )
    awarded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="achievement_awards_granted",
        help_text=(
            "Who granted it. Blank means the platform did, by criterion — "
            "which is also what makes it safe to recompute later."
        ),
    )
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoked_reason = models.CharField(max_length=255, blank=True)

    class Meta:
        db_table = "academic_achievement_awards"
        ordering = ["-awarded_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["achievement", "student"],
                name="academic_achievement_award_unique",
            ),
        ]

    def __str__(self):
        state = "revoked" if self.revoked_at else "held"
        return f"{self.student_id} · {self.achievement_id} ({state})"

    @property
    def is_automatic(self) -> bool:
        return self.awarded_by_id is None
