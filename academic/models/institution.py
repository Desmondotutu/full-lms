"""
TG-2.1: Institutional Data Model

Institution → Department → Program → Session/Term hierarchy.
Supports tenant-level configuration for academic calendars and grading policies.

Tenant-scoped: all models run inside the tenant schema.
"""
from decimal import Decimal

from django.db import models
from django.core.exceptions import ValidationError
from django.utils import timezone


# ---------------------------------------------------------------------------
# Institution
# ---------------------------------------------------------------------------

class Institution(models.Model):
    """Top-level academic institution within a tenant."""

    name = models.CharField(max_length=255)
    short_name = models.CharField(max_length=50, help_text="Abbreviation, e.g. 'MIT'")
    description = models.TextField(blank=True)

    # Branding (overrides tenant defaults for white-label)
    logo = models.ImageField(upload_to="institution_logos/", null=True, blank=True)
    primary_color = models.CharField(max_length=7, default="#1a365d")

    # Contact
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=20, blank=True)
    website = models.URLField(blank=True)
    address = models.TextField(blank=True)

    # Academic policies
    default_grading_scale = models.ForeignKey(
        "GradingScale", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="default_for_institutions",
    )
    max_credit_hours_per_term = models.PositiveSmallIntegerField(default=18)
    min_credit_hours_full_time = models.PositiveSmallIntegerField(default=12)

    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


# ---------------------------------------------------------------------------
# Department
# ---------------------------------------------------------------------------

class Department(models.Model):
    """Academic department nested under an institution."""

    institution = models.ForeignKey(
        Institution, on_delete=models.CASCADE, related_name="departments"
    )
    name = models.CharField(max_length=255)
    code = models.CharField(max_length=20, help_text="Short code, e.g. 'CS'")
    description = models.TextField(blank=True)

    # Department head
    head = models.ForeignKey(
        "accounts.CustomUser", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="departments_headed",
        help_text="User with instructor/institution_admin role",
    )

    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("institution", "code")]
        ordering = ["institution", "name"]

    def __str__(self):
        return f"{self.code} — {self.name}"


# ---------------------------------------------------------------------------
# Program
# ---------------------------------------------------------------------------

class Program(models.Model):
    """A program of study (degree, certificate, diploma)."""

    PROGRAM_TYPE_CHOICES = [
        ("certificate", "Certificate"),
        ("diploma", "Diploma"),
        ("associate", "Associate Degree"),
        ("bachelor", "Bachelor's Degree"),
        ("master", "Master's Degree"),
        ("doctorate", "Doctorate"),
        ("professional", "Professional"),
        ("non_degree", "Non-Degree"),
        ("cbta", "CBTA-Based"),
    ]

    institution = models.ForeignKey(
        Institution, on_delete=models.CASCADE, related_name="programs"
    )
    department = models.ForeignKey(
        Department, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="programs",
    )
    name = models.CharField(max_length=255)
    code = models.CharField(max_length=20, unique=True)
    program_type = models.CharField(max_length=20, choices=PROGRAM_TYPE_CHOICES)
    description = models.TextField(blank=True)

    # Credit requirements
    total_credits_required = models.PositiveSmallIntegerField()
    core_credits_required = models.PositiveSmallIntegerField(default=0)
    elective_credits_required = models.PositiveSmallIntegerField(default=0)

    # Duration in terms
    min_terms = models.PositiveSmallIntegerField(default=1)
    max_terms = models.PositiveSmallIntegerField(default=12)

    # Program-course associations for degree requirements
    required_courses = models.ManyToManyField(
        "Course", blank=True, related_name="required_for_programs",
        help_text="Courses that must be completed for this program.",
    )
    elective_courses = models.ManyToManyField(
        "Course", blank=True, related_name="elective_for_programs",
        help_text="Elective course pool for this program.",
    )

    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["institution", "program_type", "name"]

    def __str__(self):
        return f"{self.code} — {self.name}"

    def clean(self):
        total = self.core_credits_required + self.elective_credits_required
        if total > self.total_credits_required:
            raise ValidationError(
                f"Core ({self.core_credits_required}) + elective "
                f"({self.elective_credits_required}) credits exceed "
                f"total required ({self.total_credits_required})."
            )
        if self.pk and self.required_courses.filter(id__in=self.elective_courses.all()).exists():
            raise ValidationError(
                "A course cannot be both required and elective in the same program."
            )

    def credit_progress(self, completed_core: float, completed_elective: float) -> dict:
        """Return credit completion status."""
        return {
            "core_completed": completed_core,
            "core_required": self.core_credits_required,
            "elective_completed": completed_elective,
            "elective_required": self.elective_credits_required,
            "total_completed": completed_core + completed_elective,
            "total_required": self.total_credits_required,
            "is_fulfilled": (
                completed_core >= self.core_credits_required
                and completed_elective >= self.elective_credits_required
                and (completed_core + completed_elective) >= self.total_credits_required
            ),
        }


# ---------------------------------------------------------------------------
# Academic Session & Term
# ---------------------------------------------------------------------------

class AcademicSession(models.Model):
    """A named academic year/session, e.g. '2026-2027'."""

    institution = models.ForeignKey(
        Institution, on_delete=models.CASCADE, related_name="sessions"
    )
    name = models.CharField(max_length=100, help_text="e.g. 'Academic Year 2026-2027'")
    code = models.CharField(max_length=20, help_text="e.g. 'AY2026-27'")
    start_date = models.DateField()
    end_date = models.DateField()

    is_current = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [("institution", "code")]
        ordering = ["-start_date"]

    def __str__(self):
        return self.name

    def clean(self):
        if self.start_date >= self.end_date:
            raise ValidationError("Session start date must be before end date.")


class Term(models.Model):
    """A term/semester/trimester within a session."""

    TERM_TYPE_CHOICES = [
        ("semester", "Semester"),
        ("trimester", "Trimester"),
        ("quarter", "Quarter"),
        ("summer", "Summer"),
        ("winter", "Winter"),
        ("custom", "Custom"),
    ]

    session = models.ForeignKey(
        AcademicSession, on_delete=models.CASCADE, related_name="terms"
    )
    name = models.CharField(max_length=100, help_text="e.g. 'Fall Semester 2026'")
    code = models.CharField(max_length=20, help_text="e.g. 'FA2026'")
    term_type = models.CharField(max_length=20, choices=TERM_TYPE_CHOICES, default="semester")

    start_date = models.DateField()
    end_date = models.DateField()

    # Registration windows
    registration_open = models.DateField()
    registration_close = models.DateField()

    # Add/drop deadlines
    add_deadline = models.DateField(help_text="Last day to add a course")
    drop_deadline = models.DateField(help_text="Last day to drop without record")

    # Grade submission
    grade_submission_deadline = models.DateField(
        help_text="Instructors must submit grades by this date"
    )

    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [("session", "code")]
        ordering = ["-start_date"]

    def __str__(self):
        return f"{self.name} ({self.session.name})"

    def clean(self):
        errors = {}
        if self.start_date >= self.end_date:
            errors["end_date"] = "Term end date must be after start date."
        if self.registration_open >= self.registration_close:
            errors["registration_close"] = "Registration close must be after open."
        if self.add_deadline > self.end_date:
            errors["add_deadline"] = "Add deadline cannot be after term end."
        if self.drop_deadline > self.end_date:
            errors["drop_deadline"] = "Drop deadline cannot be after term end."
        if self.grade_submission_deadline > self.end_date:
            errors["grade_submission_deadline"] = "Grade submission deadline cannot be after term end."
        if errors:
            raise ValidationError(errors)

    @property
    def is_registration_open(self):
        today = timezone.now().date()
        return self.registration_open <= today <= self.registration_close

    @property
    def can_add_courses(self):
        return timezone.now().date() <= self.add_deadline

    @property
    def can_drop_courses(self):
        return timezone.now().date() <= self.drop_deadline


# ---------------------------------------------------------------------------
# Grading Scale
# ---------------------------------------------------------------------------

class GradingScale(models.Model):
    """
    Configurable grading scale supporting letter grades, percentages,
    pass/fail, competence (Competent / Not Yet Competent), and custom
    schemes.
    """

    SCALE_TYPE_CHOICES = [
        ("letter", "Letter Grade (A-F)"),
        ("percentage", "Percentage (0-100)"),
        ("pass_fail", "Pass/Fail"),
        ("competence", "Competence (Competent / Not Yet Competent)"),
        ("custom", "Custom"),
    ]
    SCALE_TYPES = frozenset(value for value, _label in SCALE_TYPE_CHOICES)

    institution = models.ForeignKey(
        Institution, on_delete=models.CASCADE, related_name="grading_scales"
    )
    name = models.CharField(max_length=100, help_text="e.g. 'Standard 4.0 Scale'")
    scale_type = models.CharField(max_length=20, choices=SCALE_TYPE_CHOICES)
    description = models.TextField(blank=True)
    is_default = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["institution", "name"]

    def __str__(self):
        return f"{self.name} ({self.get_scale_type_display()})"

    def clean(self):
        if self.scale_type not in self.SCALE_TYPES:
            raise ValidationError(
                {"scale_type": f"Invalid scale type: {self.scale_type!r}."}
            )

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)
        if self.is_default:
            # Single default per institution: setting this scale as the
            # default clears the flag on every sibling, so the gradebook's
            # is_default fallback can never be ambiguous.
            type(self).objects.filter(
                institution_id=self.institution_id, is_default=True,
            ).exclude(pk=self.pk).update(is_default=False)

    def grade_for_percentage(self, percentage) -> "GradePoint | None":
        """The band a percentage falls in — the scale's actual conversion.

        Picks the highest band whose floor the figure has reached, so an
        institution that leaves a sliver undefined between two bands (say
        89.99–90.00) still gets the grade the student holds rather than
        nothing. Reads the bands through the relation, so a roster converts
        every student against one prefetched scale instead of querying per
        student.
        """
        figure = Decimal(str(percentage))
        best = None
        for band in self.grade_points.all():
            if figure >= band.min_percentage and (
                best is None or band.min_percentage > best.min_percentage
            ):
                best = band
        return best


class GradePoint(models.Model):
    """A single grade within a grading scale."""

    grading_scale = models.ForeignKey(
        GradingScale, on_delete=models.CASCADE, related_name="grade_points"
    )
    # Widened from 5 so competence bands can carry their full verdict
    # ("Competent" / "Not Yet Competent"), not just letter grades.
    letter_grade = models.CharField(
        max_length=32,
        help_text="e.g. 'A', 'A-', 'B+', 'Competent', 'Not Yet Competent'",
    )
    grade_point = models.DecimalField(
        max_digits=4, decimal_places=2,
        help_text="Numeric value, e.g. 4.00 for A, 3.67 for A-",
    )
    min_percentage = models.DecimalField(
        max_digits=5, decimal_places=2,
        help_text="Minimum percentage for this grade, e.g. 90.00",
    )
    max_percentage = models.DecimalField(
        max_digits=5, decimal_places=2,
        help_text="Maximum percentage for this grade, e.g. 100.00",
    )
    is_passing = models.BooleanField(default=True)
    sort_order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["grading_scale", "sort_order"]
        unique_together = [("grading_scale", "letter_grade")]

    #: The only band labels a competence schema may carry, mapped to the
    #: passing verdict each label means. ``is_passing`` is derived from
    #: the label for competence (and pass/fail) bands, so a band can
    #: never be labelled "Not Yet Competent" yet marked passing.
    COMPETENCE_LABELS = {
        "competent": True,
        "not yet competent": False,
    }
    PASS_FAIL_LABELS = {
        "pass": True,
        "fail": False,
    }

    def __str__(self):
        return f"{self.letter_grade} ({self.grade_point})"

    def clean(self):
        errors = {}
        if self.min_percentage is not None and self.max_percentage is not None:
            if self.min_percentage > self.max_percentage:
                errors["min_percentage"] = (
                    "Minimum percentage cannot exceed maximum percentage."
                )
            if self.min_percentage < 0 or self.max_percentage > 100:
                errors["max_percentage"] = (
                    "Band percentages must lie within 0-100."
                )
        scale_type = None
        if self.grading_scale_id:
            scale_type = self.grading_scale.scale_type
        label = (self.letter_grade or "").strip().lower()
        if scale_type == "competence":
            if label not in self.COMPETENCE_LABELS:
                errors["letter_grade"] = (
                    "Competence bands must be labelled 'Competent' or "
                    "'Not Yet Competent'."
                )
            else:
                self.is_passing = self.COMPETENCE_LABELS[label]
        elif scale_type == "pass_fail" and label in self.PASS_FAIL_LABELS:
            self.is_passing = self.PASS_FAIL_LABELS[label]
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.clean()
        return super().save(*args, **kwargs)

    def percentage_to_grade(self, percentage: float) -> "GradePoint | None":
        """Map a numeric percentage to a grade within this scale."""
        return self.grading_scale.grade_for_percentage(percentage)
