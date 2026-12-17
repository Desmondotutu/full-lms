"""
Course groups — group sets and membership.

Blackboard Learn Ultra parity Phase C (docs/compare/blackboard-gap-analysis.md,
matrix rows #33, #43–45, #47):

- GroupSet: a container of groups for one offering, with an enrollment
  strategy (manual / random / self_enrollment) and an optional
  self-enrollment window.
- CourseGroup: a named group inside a set.
- GroupMembership: enrollment-scoped membership (mirrors attendance).
  Membership is per (group, enrollment); a student joins at most one
  group per set.

Group assignments (row #33) apply a single score to every member of a
group with optional per-student overrides (row #46) — see
academic.services.group_service.apply_group_grade.
"""

from django.conf import settings
from django.db import models


class GroupSet(models.Model):
    """A set of course groups for one offering."""

    ENROLL_TYPE_CHOICES = [
        ("manual", "Manual — instructor assigns members"),
        ("random", "Random — instructor distributes enrollments"),
        ("self_enrollment", "Self-enrollment — students join"),
    ]

    offering = models.ForeignKey(
        "academic.CourseOffering",
        on_delete=models.CASCADE,
        related_name="group_sets",
    )
    name = models.CharField(max_length=255)
    enroll_type = models.CharField(
        max_length=20,
        choices=ENROLL_TYPE_CHOICES,
        default="manual",
    )
    max_group_size = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Maximum members per group. Null = unlimited.",
    )
    self_enroll_from = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Self-enrollment opens at this time (optional).",
    )
    self_enroll_until = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Self-enrollment closes at this time (optional).",
    )
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="group_sets_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["offering", "name"]
        unique_together = [("offering", "name")]

    def __str__(self):
        return f"{self.offering} — {self.name}"


class CourseGroup(models.Model):
    """A named group inside a group set."""

    group_set = models.ForeignKey(
        GroupSet,
        on_delete=models.CASCADE,
        related_name="groups",
    )
    name = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["group_set", "name"]
        unique_together = [("group_set", "name")]

    def __str__(self):
        return f"{self.group_set.name} / {self.name}"

    @property
    def member_count(self) -> int:
        return self.memberships.count()


class GroupMembership(models.Model):
    """One student's membership in a course group (enrollment-scoped)."""

    group = models.ForeignKey(
        CourseGroup,
        on_delete=models.CASCADE,
        related_name="memberships",
    )
    enrollment = models.ForeignKey(
        "academic.Enrollment",
        on_delete=models.CASCADE,
        related_name="group_memberships",
    )
    added_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="group_memberships_added",
        help_text="Null when the student joined via self-enrollment.",
    )
    joined_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["group", "enrollment__student__last_name"]
        unique_together = [("group", "enrollment")]

    def __str__(self):
        return f"{self.enrollment.student} → {self.group}"
