"""
Course-level teaching roles (TG-6.3).

A CourseOffering historically had a single `instructor` FK. Real course
administration needs multiple people in distinct course-level roles:

- instructor: full teaching control of the offering
- course_builder: can edit modules/content/assessments but not grades
- ta / assistant: grading + chat moderation, no content editing
- examiner: can grade and view gradebook (assessment-focused role)

The primary instructor remains on `CourseOffering.instructor` for backwards
compatibility; TeachingAssignment rows are additive and audited.
"""

from django.conf import settings
from django.db import models
from django.core.exceptions import ValidationError


class TeachingAssignment(models.Model):
    """A per-offering teaching role assigned to a user."""

    ROLE_CHOICES = [
        ("instructor", "Instructor"),
        ("course_builder", "Course Builder"),
        ("ta", "Teaching Assistant"),
        ("assistant", "Assistant"),
        ("examiner", "Examiner"),
    ]

    offering = models.ForeignKey(
        "academic.CourseOffering",
        on_delete=models.CASCADE,
        related_name="teaching_assignments",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="teaching_assignments",
        limit_choices_to={"role__in": ["instructor", "tenant_admin"]},
        help_text="User holding this course-level role (staff/instructor accounts).",
    )
    role = models.CharField(max_length=30, choices=ROLE_CHOICES)
    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="teaching_assignments_granted",
    )
    assigned_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "teaching_assignments"
        ordering = ["offering_id", "role", "user_id"]
        unique_together = [("offering", "user")]

    def __str__(self):
        return f"{self.user} → {self.offering} ({self.role})"

    def clean(self):
        # The primary instructor implicitly holds the instructor role; a
        # duplicate explicit row would be redundant.
        if (
            self.role == "instructor"
            and self.offering.instructor_id == self.user_id
        ):
            raise ValidationError(
                "This user is already the primary instructor of the offering."
            )
