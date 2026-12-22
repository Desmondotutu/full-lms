"""
Activity instrumentation (P2 item 9 — Blackboard Course Activity /
Retention Center / Student Activity Details parity).

Until now nothing recorded *when* a user last touched the platform or a
course, so "inactive for 7 days", "last access" and every at-risk rule
built on them were unanswerable. These four models are that substrate:

* :class:`UserActivity` — one row per user: platform last access.
* :class:`CourseAccessRecord` — one row per (user, offering): per-course
  last access. Offering-scoped because enrolment, gradebook and the
  analytics tab are all offering-scoped; the course is reachable through
  ``offering.course``.
* :class:`RetentionSettings` — per-offering at-risk thresholds.
* :class:`RetentionAlert` — one row per (offering, student, rule),
  upserted by evaluation; acknowledge/dismiss/resolve are status
  transitions on that row, never new rows, so an instructor's dismissal
  survives re-evaluation while the condition persists.

Writes are throttled in ``academic.services.activity_tracking_service``
(at most one write per user/course per throttle window), so
``access_count`` counts throttled access buckets, not raw requests.
"""
from __future__ import annotations

from decimal import Decimal

from django.conf import settings
from django.db import models
from django.utils import timezone

from core.constants import DEFAULT_PASS_MARK


class UserActivity(models.Model):
    """Platform-wide last access for one user (not last *login*)."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name="activity",
    )
    first_access_at = models.DateTimeField(default=timezone.now)
    last_access_at = models.DateTimeField(default=timezone.now, db_index=True)
    access_count = models.PositiveIntegerField(default=1)

    class Meta:
        verbose_name = "User activity"
        verbose_name_plural = "User activity"

    def __str__(self):
        return f"{self.user} last access {self.last_access_at:%Y-%m-%d %H:%M}"


class CourseAccessRecord(models.Model):
    """Per-course (offering) last access for one user."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name="course_access_records",
    )
    offering = models.ForeignKey(
        "academic.CourseOffering", on_delete=models.CASCADE,
        related_name="access_records",
    )
    first_access_at = models.DateTimeField(default=timezone.now)
    last_access_at = models.DateTimeField(default=timezone.now, db_index=True)
    access_count = models.PositiveIntegerField(default=1)

    class Meta:
        unique_together = [("user", "offering")]
        indexes = [
            models.Index(fields=["offering", "-last_access_at"]),
            models.Index(fields=["user", "-last_access_at"]),
        ]

    def __str__(self):
        return f"{self.user} → offering {self.offering_id} @ {self.last_access_at:%Y-%m-%d %H:%M}"


class RetentionSettings(models.Model):
    """Configurable at-risk thresholds for one offering.

    Defaults mirror the task spec: inactive > 7 days, ≥ 1 missed due
    date, grade below the TOE pass mark (70, ``core.constants``).
    """

    offering = models.OneToOneField(
        "academic.CourseOffering", on_delete=models.CASCADE,
        related_name="retention_settings",
    )
    enabled = models.BooleanField(default=True)
    inactivity_days = models.PositiveIntegerField(default=7)
    missed_threshold = models.PositiveIntegerField(default=1)
    grade_below_percent = models.DecimalField(
        max_digits=5, decimal_places=2, default=DEFAULT_PASS_MARK,
        help_text="Alert when the current grade % is below this (default: pass mark).",
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name="retention_settings_updated",
    )
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Retention settings for offering {self.offering_id}"


class RetentionAlert(models.Model):
    """One at-risk rule firing for one student in one offering."""

    class Rule(models.TextChoices):
        INACTIVE = "inactive", "Inactive"
        MISSED_WORK = "missed_work", "Missed due dates"
        LOW_GRADE = "low_grade", "Grade below threshold"

    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        ACKNOWLEDGED = "acknowledged", "Acknowledged"
        DISMISSED = "dismissed", "Dismissed"
        RESOLVED = "resolved", "Resolved"

    offering = models.ForeignKey(
        "academic.CourseOffering", on_delete=models.CASCADE,
        related_name="retention_alerts",
    )
    student = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name="retention_alerts",
    )
    rule = models.CharField(max_length=20, choices=Rule.choices)
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.ACTIVE,
        db_index=True,
    )
    detail = models.JSONField(
        default=dict, blank=True,
        help_text="Rule evidence at last evaluation (days inactive, missed count, grade…).",
    )
    first_triggered_at = models.DateTimeField(default=timezone.now)
    last_triggered_at = models.DateTimeField(default=timezone.now)
    resolved_at = models.DateTimeField(null=True, blank=True)
    acknowledged_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name="retention_alerts_acknowledged",
    )
    acknowledged_at = models.DateTimeField(null=True, blank=True)
    dismissed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name="retention_alerts_dismissed",
    )
    dismissed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        unique_together = [("offering", "student", "rule")]
        ordering = ["status", "-last_triggered_at"]
        indexes = [models.Index(fields=["offering", "status"])]

    def __str__(self):
        return f"{self.rule} alert: {self.student} in offering {self.offering_id} ({self.status})"
