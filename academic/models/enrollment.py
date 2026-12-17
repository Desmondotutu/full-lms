"""
TG-2.3: Enrollment and Registration models

Enrollment records, business rule enforcement data, add/drop request workflow,
and bulk import tracking.
"""

from django.db import models
from django.utils import timezone


class Enrollment(models.Model):
    """
    The enrollment of a student in a course offering.

    Every add/drop produces audit trail entries. Enrollment is the source of
    truth for what courses a student is taking.
    """

    STATUS_CHOICES = [
        ("active", "Active"),
        ("dropped", "Dropped"),
        ("completed", "Completed"),
        ("incomplete", "Incomplete"),
        ("waitlisted", "Waitlisted"),
    ]

    student = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.CASCADE,
        related_name="enrollments",
        limit_choices_to={"role": "student"},
    )
    course_offering = models.ForeignKey(
        "academic.CourseOffering",
        on_delete=models.CASCADE,
        related_name="enrollments",
    )
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="active")
    enrolled_at = models.DateTimeField(default=timezone.now)

    # Source tracking
    enrollment_source = models.CharField(
        max_length=50,
        default="self",
        help_text="How enrollment was created: self, bulk_import, admin, override",
    )

    # Timestamps
    dropped_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    # Optimistic concurrency
    version = models.PositiveIntegerField(default=1, help_text="Optimistic lock version")

    class Meta:
        unique_together = [("student", "course_offering")]
        ordering = ["course_offering__term", "student__last_name"]

    def __str__(self):
        return f"{self.student} → {self.course_offering} ({self.status})"

    def save(self, *args, **kwargs):
        self.version += 1
        super().save(*args, **kwargs)


class EnrollmentAudit(models.Model):
    """
    Append-only audit trail for every enrollment change.

    Records actor, timestamp, reason, prior state, and resulting state
    for every add/drop/completion event (roadmap §8.2).
    """

    enrollment = models.ForeignKey(Enrollment, on_delete=models.CASCADE, related_name="audit_log")
    actor = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.SET_NULL,
        null=True,
        related_name="enrollment_actions",
        db_constraint=False,
    )
    action = models.CharField(max_length=50)  # enrolled, dropped, completed, waitlisted
    prior_status = models.CharField(max_length=20, blank=True)
    new_status = models.CharField(max_length=20)
    reason = models.TextField(blank=True)
    timestamp = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-timestamp"]
        verbose_name_plural = "Enrollment audit entries"

    def __str__(self):
        return f"{self.enrollment} — {self.action} at {self.timestamp}"


class AddDropRequest(models.Model):
    """
    Add/drop request workflow.

    Student-initiated, with instructor/advisor approval chain.
    """

    REQUEST_TYPE_CHOICES = [
        ("add", "Add Course"),
        ("drop", "Drop Course"),
    ]
    STATUS_CHOICES = [
        ("pending", "Pending"),
        ("approved", "Approved"),
        ("denied", "Denied"),
        ("cancelled", "Cancelled"),
    ]

    student = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.CASCADE,
        related_name="add_drop_requests",
    )
    course_offering = models.ForeignKey(
        "academic.CourseOffering",
        on_delete=models.CASCADE,
        related_name="add_drop_requests",
    )
    request_type = models.CharField(max_length=10, choices=REQUEST_TYPE_CHOICES)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="pending")
    reason = models.TextField(blank=True)

    # Approval chain
    reviewed_by = models.ForeignKey(
        "accounts.CustomUser",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="add_drop_reviews",
    )
    review_notes = models.TextField(blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)

    # Optimistic concurrency
    version = models.PositiveIntegerField(default=1)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.student} {self.request_type} {self.course_offering}"


# ---------------------------------------------------------------------------
# Business Rule Engine for Enrollment
# ---------------------------------------------------------------------------


class EnrollmentRules:
    """
    Stateless enrollment business rules.

    All rules return (passed: bool, error_message: str).
    Rules are composable — callers can run all rules and collect violations.
    """

    @staticmethod
    def check_prerequisites(student, course_offering) -> tuple[bool, str]:
        """Verify student has completed all prerequisites."""
        prereqs = course_offering.course.prerequisites.all()
        if not prereqs:
            return True, ""

        completed_courses = Enrollment.objects.filter(
            student=student,
            status__in=["completed", "active"],
        ).values_list("course_offering__course", flat=True)

        missing = prereqs.exclude(id__in=completed_courses)
        if missing.exists():
            names = ", ".join(missing.values_list("code", flat=True))
            return False, f"Missing prerequisites: {names}"
        return True, ""

    @staticmethod
    def check_capacity(student, course_offering) -> tuple[bool, str]:
        """Verify the course offering has available seats."""
        if course_offering.is_full:
            return False, f"{course_offering} is full ({course_offering.capacity} seats)."
        return True, ""

    @staticmethod
    def check_duplicate_enrollment(student, course_offering) -> tuple[bool, str]:
        """Prevent duplicate active enrollments."""
        if Enrollment.objects.filter(
            student=student,
            course_offering=course_offering,
            status__in=["active", "completed"],
        ).exists():
            return False, "Already enrolled in this course offering."
        return True, ""

    @staticmethod
    def check_add_deadline(student, course_offering) -> tuple[bool, str]:
        """Verify the add deadline hasn't passed."""
        if not course_offering.term.can_add_courses:
            return False, f"Add deadline passed ({course_offering.term.add_deadline})."
        return True, ""

    @staticmethod
    def check_drop_deadline(course_offering) -> tuple[bool, str]:
        """Verify the drop deadline hasn't passed."""
        if not course_offering.term.can_drop_courses:
            return False, f"Drop deadline passed ({course_offering.term.drop_deadline})."
        return True, ""

    @staticmethod
    def check_schedule_conflict(student, course_offering) -> tuple[bool, str]:
        """Detect time conflicts with existing enrollments."""
        if not course_offering.schedule_days or not course_offering.schedule_start_time:
            return True, ""

        active_offerings = CourseOffering.objects.filter(
            enrollments__student=student,
            enrollments__status="active",
            schedule_days=course_offering.schedule_days,
        ).exclude(id=course_offering.id)

        for other in active_offerings:
            if other.schedule_start_time and other.schedule_end_time:
                # Normalize times to minutes-since-midnight to handle both
                # datetime.time and string inputs from fixtures.
                def _minutes(t):
                    if isinstance(t, str):
                        parts = t.split(":")
                        return int(parts[0]) * 60 + int(parts[1])
                    return t.hour * 60 + t.minute

                cs = _minutes(course_offering.schedule_start_time)
                ce = _minutes(course_offering.schedule_end_time)
                os = _minutes(other.schedule_start_time)
                oe = _minutes(other.schedule_end_time)

                if cs < oe and ce > os:
                    return False, f"Schedule conflict with {other}"
        return True, ""

    @classmethod
    def validate_add(cls, student, course_offering) -> list[str]:
        """Run all add rules, return list of violation messages."""
        violations = []
        for check in [
            cls.check_prerequisites,
            cls.check_capacity,
            cls.check_duplicate_enrollment,
            cls.check_add_deadline,
            cls.check_schedule_conflict,
        ]:
            passed, msg = check(student, course_offering)
            if not passed:
                violations.append(msg)
        return violations

    @classmethod
    def validate_drop(cls, student, course_offering) -> list[str]:
        """Run all drop rules, return list of violation messages."""
        violations = []
        passed, msg = cls.check_drop_deadline(course_offering)
        if not passed:
            violations.append(msg)
        return violations


# Circular import avoidance
from .course import CourseOffering
