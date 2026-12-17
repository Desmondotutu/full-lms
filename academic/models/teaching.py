"""
Course-level teaching roles (TG-6.3).

A CourseOffering historically had a single `instructor` FK. Real course
administration needs multiple people in distinct course-level roles:

- instructor: full teaching control of the offering
- course_builder: can edit modules/content/assessments but not grades
- ta / assistant: grading + chat moderation, no content editing
- examiner: can grade and view gradebook (assessment-focused role)

The role set mirrors `core_platform.rbac.COURSE_ROLE_PERMISSIONS` — that
dict is canonical, this choices list only drives admin-form labels and
validation. `tests/security/test_role_model.py` asserts the two agree, so
adding a course role to one without the other fails loudly.

The primary instructor remains on `CourseOffering.instructor` for backwards
compatibility; TeachingAssignment rows are additive and audited.
"""

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


class TeachingAssignment(models.Model):
    """A per-offering teaching role assigned to a user."""

    # Kept explicit (rather than generated) because Django's migration
    # serializer needs a stable list. tests/security/test_role_model.py
    # asserts these keys match rbac.COURSE_ROLE_PERMISSIONS exactly.
    ROLE_CHOICES = [
        ("instructor", "Instructor"),
        ("course_builder", "Course Builder"),
        ("facilitator", "Facilitator"),
        ("grader", "Grader"),
        ("ta", "Teaching Assistant"),
        ("assistant", "Assistant (legacy)"),
        ("live_session_host", "Live Session Host"),
        ("examiner", "Examiner"),
        ("chief_flight_instructor", "Chief Flight Instructor"),
        ("student", "Student"),
        ("guest", "Guest"),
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
        # `student` is allowed: a course-level TA is often a senior student,
        # which is exactly the case Part I §1.2 says the two layers exist for.
        # Literal list because limit_choices_to is embedded in a migration and
        # must serialize; tests/security/test_role_model.py asserts it matches
        # course_access.assignable_teaching_roles().
        limit_choices_to={
            "role__in": [
                "platform_admin",
                "institution_admin",
                "instructor",
                "chief_flight_instructor",
                "course_admin",
                "training_coordinator",
                "examiner",
                "student",
            ]
        },
        help_text="User holding this course-level role.",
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
        if self.role == "instructor" and self.offering.instructor_id == self.user_id:
            raise ValidationError("This user is already the primary instructor of the offering.")

        # One course role per user per *course*. unique_together already
        # restricts one row per (offering, user), but a Course can run
        # several sections, and holding "Grader" in section 01 while holding
        # "Course Builder" in section 02 of the same course produces two
        # conflicting answers to "what are you in this course" — which the
        # course view, the roster and the audit trail all have to pick one
        # of. The reference model is explicit that a user holds a single
        # course role at a time while that role carries many permissions.
        if self.user_id and self.offering_id:
            siblings = TeachingAssignment.objects.filter(
                user_id=self.user_id,
                offering__course_id=self.offering.course_id,
            ).exclude(pk=self.pk)
            clash = siblings.exclude(role=self.role).first()
            if clash is not None:
                raise ValidationError(
                    f"This user is already “{clash.get_role_display()}” in "
                    f"{self.offering.course.code} (section "
                    f"{clash.offering.section}). A user holds one course "
                    f"role per course; change it instead of adding another."
                )
