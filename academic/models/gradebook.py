"""
TG-2.4: Gradebook and Academic Records

Weighted grade calculation engine with documented rounding rules,
moderation → publication → correction workflow, and golden-data test support.

Total Score = Σ(Earned_i / Maximum_i × Weight_i)

Rounding: intermediate calculations use Decimal(10,5), final grade
rounded to configured precision (default 2 decimal places).
"""
import logging

from decimal import Decimal, ROUND_HALF_UP
from django.db import models
from django.core.exceptions import ValidationError
from django.utils import timezone

logger = logging.getLogger(__name__)


def _decimal_to_float(obj):
    """Recursively convert Decimal values in dicts/lists to float for JSON storage."""
    if isinstance(obj, Decimal):
        return float(obj)
    if isinstance(obj, dict):
        return {k: _decimal_to_float(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_decimal_to_float(v) for v in obj]
    return obj


# ---------------------------------------------------------------------------
# Assessment Component
# ---------------------------------------------------------------------------

AGGREGATION_CHOICES = [
    ("weighted", "Weighted mean of grades"),
    ("mean", "Mean of grades"),
    ("simple_weighted", "Simple weighted mean of grades"),
    ("natural", "Natural / sum of grades"),
    ("extra_credit", "Mean of grades with extra credit"),
    ("median", "Median"),
    ("min", "Minimum"),
    ("max", "Maximum"),
    ("mode", "Mode"),
]


class GradeCategory(models.Model):
    """A gradebook category that groups components and child categories."""

    course_offering = models.ForeignKey(
        "academic.CourseOffering", on_delete=models.CASCADE,
        related_name="grade_categories",
    )
    parent = models.ForeignKey(
        "self", on_delete=models.CASCADE, null=True, blank=True,
        related_name="children",
    )
    name = models.CharField(max_length=255)
    aggregation = models.CharField(
        max_length=20, choices=AGGREGATION_CHOICES, default="weighted",
    )
    weight = models.DecimalField(max_digits=7, decimal_places=2, default=100)
    keep_highest = models.PositiveSmallIntegerField(default=0)
    drop_lowest = models.PositiveSmallIntegerField(default=0)
    aggregate_only_graded = models.BooleanField(
        default=True,
        help_text="If false, empty grades count as zero in this category.",
    )
    hidden = models.BooleanField(default=False)
    order = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["course_offering_id", "order", "id"]

    def __str__(self):
        return self.name

    def clean(self):
        errors = {}
        if self.parent_id:
            if self.parent.course_offering_id != self.course_offering_id:
                errors["parent"] = (
                    "The parent category must belong to the same offering."
                )
            ancestor = self.parent
            while ancestor is not None:
                if ancestor.pk == self.pk:
                    errors["parent"] = "A category cannot be its own ancestor."
                    break
                ancestor = ancestor.parent
        if self.weight is not None and self.weight < 0:
            errors["weight"] = "Weight cannot be negative."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)


class GradebookSettings(models.Model):
    """Offering-level gradebook aggregation settings."""

    course_offering = models.OneToOneField(
        "academic.CourseOffering", on_delete=models.CASCADE,
        related_name="gradebook_settings",
    )
    aggregation = models.CharField(
        max_length=20, choices=AGGREGATION_CHOICES, default="weighted",
    )
    # Automatic zeros (E14): when on, a past-due graded item with no
    # submission materialises as a missing ScoreEntry (0) and counts in
    # totals. Exempt/excused entries are never auto-zeroed.
    auto_zero_enabled = models.BooleanField(
        default=False,
        help_text="Past-due unsubmitted items count as zero automatically.",
    )
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Gradebook settings for {self.course_offering}"


class AssessmentComponent(models.Model):
    """
    An assessable component within a course offering.

    Components are weighted and together form the course's total grade.
    Examples: Midterm Exam (30%), Final Exam (40%), Homework (20%), Participation (10%).
    """

    SUBMISSION_STATUSES = [
        ("pending", "Not Submitted"),
        ("graded", "Graded"),
        ("missing", "Missing"),
        ("excused", "Excused"),
        ("late", "Late"),
        ("exempt", "Exempt"),
    ]

    course_offering = models.ForeignKey(
        "academic.CourseOffering", on_delete=models.CASCADE,
        related_name="assessment_components",
    )
    name = models.CharField(max_length=255, help_text="e.g. 'Final Exam', 'Homework 1'")
    description = models.TextField(blank=True)
    max_score = models.DecimalField(max_digits=7, decimal_places=2, default=100)
    weight = models.DecimalField(
        max_digits=5, decimal_places=2,
        help_text="Weight as percentage, e.g. 30.00 for 30%",
    )
    order = models.PositiveSmallIntegerField(default=0)
    category = models.ForeignKey(
        GradeCategory, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="components",
    )
    hidden = models.BooleanField(
        default=False, help_text="Hidden items count in totals but are hidden from students.",
    )
    is_extra_credit = models.BooleanField(default=False)
    # Offline submissions (Blackboard parity row #38): grades are entered
    # manually by the instructor; no online submission is expected.
    is_offline = models.BooleanField(
        default=False,
        help_text="Work submitted outside the system (e.g. paper); graded manually.",
    )
    # Due date for automatic zeros (E14). When blank, the due date of a
    # linked Assignment (grade_component) is used instead.
    due_at = models.DateTimeField(
        null=True, blank=True,
        help_text="When this item is due; drives automatic zeros.",
    )
    # SCORM -> gradebook (C6): the package whose best-attempt score feeds
    # this column. SET_NULL (not CASCADE) so deleting a package preserves
    # the grades already earned in its column. One column per
    # (offering, package) — see Meta constraint below.
    scorm_package = models.ForeignKey(
        "academic.SCORMPackage", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="grade_components",
        help_text="SCORM package whose score feeds this column, if any.",
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["course_offering", "order"]
        unique_together = [("course_offering", "name")]
        constraints = [
            models.UniqueConstraint(
                fields=["course_offering", "scorm_package"],
                condition=models.Q(scorm_package__isnull=False),
                name="uniq_scorm_component_per_offering",
            ),
        ]

    def __str__(self):
        return f"{self.course_offering} — {self.name} ({self.weight}%)"

    def clean(self):
        if (self.category_id and self.course_offering_id
                and self.category.course_offering_id != self.course_offering_id):
            raise ValidationError(
                {"category": "The category must belong to the same offering."}
            )
        # Validate weight totals within the course offering
        total = (
            AssessmentComponent.objects
            .filter(course_offering=self.course_offering)
            .exclude(pk=self.pk)
            .aggregate(total=models.Sum("weight"))["total"] or Decimal("0")
        )
        total += self.weight
        if total > Decimal("100"):
            raise ValidationError(
                f"Total weight ({total}%) exceeds 100% for {self.course_offering}."
            )


# ---------------------------------------------------------------------------
# Score Entry
# ---------------------------------------------------------------------------

class ScoreEntry(models.Model):
    """
    A single student's score on an assessment component.

    Handles all submission statuses:
      - graded: earned_score is the actual score
      - missing: no submission received (counts as 0 in calculations)
      - excused: exempted with reason (excluded from calculations)
      - late: submitted late (scored but flagged)
      - exempt: excluded from calculations entirely
    """

    STATUS_CHOICES = [
        ("pending", "Not Submitted"),
        ("graded", "Graded"),
        ("missing", "Missing"),
        ("excused", "Excused"),
        ("late", "Late"),
        ("exempt", "Exempt"),
    ]

    student = models.ForeignKey(
        "accounts.CustomUser", on_delete=models.CASCADE,
        related_name="score_entries",
    )
    component = models.ForeignKey(
        AssessmentComponent, on_delete=models.CASCADE,
        related_name="score_entries",
    )
    earned_score = models.DecimalField(max_digits=7, decimal_places=2, null=True, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="pending")
    notes = models.TextField(blank=True)

    # Phase 4 overrides and flags. An override replaces earned_score and
    # keeps the previous value in raw_earned_score.
    raw_earned_score = models.DecimalField(
        max_digits=7, decimal_places=2, null=True, blank=True,
    )
    is_overridden = models.BooleanField(default=False)
    override_reason = models.TextField(blank=True)
    is_excluded = models.BooleanField(
        default=False, help_text="Excluded grades stay stored but do not count.",
    )
    # Post grades (E17): posting gates student visibility — a student only
    # ever sees posted grades in the report/grid/list APIs, mirroring the
    # assignment grade release workflow (workflow_state="released").
    # Entries are posted on creation by default so existing gradebooks keep
    # their current visibility; unposting withdraws a grade from students
    # (staff totals and views are unaffected) until it is posted again.
    is_posted = models.BooleanField(
        default=True,
        help_text="Posted grades are visible to the student; unposted are not.",
    )
    posted_at = models.DateTimeField(null=True, blank=True)
    is_locked = models.BooleanField(default=False)
    is_hidden = models.BooleanField(default=False)

    # Moderation
    is_moderated = models.BooleanField(default=False)
    moderated_by = models.ForeignKey(
        "accounts.CustomUser", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="moderated_scores",
    )
    moderated_at = models.DateTimeField(null=True, blank=True)

    graded_by = models.ForeignKey(
        "accounts.CustomUser", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="grades_assigned",
    )
    graded_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("student", "component")]
        ordering = ["component", "student__last_name"]

    def __str__(self):
        return f"{self.student} — {self.component.name}: {self.earned_score or '—'}"


class GradeHistory(models.Model):
    """Audit log of grade changes for one student and component."""

    course_offering = models.ForeignKey(
        "academic.CourseOffering", on_delete=models.CASCADE,
        related_name="grade_history",
    )
    student = models.ForeignKey(
        "accounts.CustomUser", on_delete=models.CASCADE,
        related_name="grade_history",
    )
    component = models.ForeignKey(
        AssessmentComponent, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="history",
    )
    action = models.CharField(max_length=30)
    old_score = models.DecimalField(
        max_digits=7, decimal_places=2, null=True, blank=True,
    )
    new_score = models.DecimalField(
        max_digits=7, decimal_places=2, null=True, blank=True,
    )
    old_status = models.CharField(max_length=20, blank=True)
    new_status = models.CharField(max_length=20, blank=True)
    reason = models.TextField(blank=True)
    changed_by = models.ForeignKey(
        "accounts.CustomUser", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="grade_history_changed",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["student", "component"]),
            models.Index(fields=["course_offering", "created_at"]),
        ]

    def __str__(self):
        return f"{self.action} — {self.student_id} / {self.component_id}"


# ---------------------------------------------------------------------------
# Grade Calculation Engine
# ---------------------------------------------------------------------------

class GradeCalculator:
    """
    Weighted grade calculation engine.

    Formula: Total Score = Σ(Earned_i / Maximum_i × Weight_i)

    Rounding rules (documented and tested):
    - Component ratio (Earned_i / Maximum_i): Decimal(10,5)
    - Weighted contribution: Decimal(10,5) before rounding
    - Final total: rounded to configured precision (default 2dp) using ROUND_HALF_UP

    Excused/exempt components: excluded from calculation entirely.
    Missing components: treated as earned_score = 0.
    Late components: scored normally but flagged.
    """

    DEFAULT_DECIMAL_PRECISION = Decimal("1.00")  # 2 decimal places

    def __init__(self, precision: int = 2):
        self.precision = Decimal(f"1.{'0' * precision}")
        self._ROUND_HALF_UP = ROUND_HALF_UP

    def calculate_component_ratio(
        self,
        earned: Decimal,
        maximum: Decimal,
    ) -> Decimal:
        """Earned_i / Maximum_i, clamped to [0, 1]."""
        if maximum == 0:
            return Decimal("0")
        ratio = earned / maximum
        if ratio < 0:
            return Decimal("0")
        if ratio > 1:
            return Decimal("1")
        return ratio

    def calculate_component_contribution(
        self,
        earned: Decimal,
        maximum: Decimal,
        weight: Decimal,
    ) -> Decimal:
        """(Earned_i / Maximum_i) × Weight_i"""
        ratio = self.calculate_component_ratio(earned, maximum)
        return (ratio * weight).quantize(Decimal("0.00001"), rounding=ROUND_HALF_UP)

    def calculate_total(
        self,
        scores: list[dict],
        mode: str = "weighted",
    ) -> dict:
        """
        Calculate total overall grade from a list of score dicts.

        ``mode``:
          - "weighted" (default): Σ(earned/max × weight), weights sum to 100.
          - "points": cumulative points earned / points possible × 100.

        Returns:
            {
                "total": Decimal,
                "percentage": Decimal,
                "mode": str,
                "components_count": int,
                "components_counted": int,
                "components_excluded": int,
                "breakdown": [{name, ratio, contribution, status}],
            }
        """
        if mode == "points":
            return self._calculate_points(scores)

        total = Decimal("0")
        counted = 0
        excluded = 0
        breakdown = []

        for s in scores:
            # Excused/exempt components are excluded entirely
            if s["status"] in ("excused", "exempt"):
                excluded += 1
                breakdown.append({
                    "name": s.get("name", ""),
                    "ratio": Decimal("0"),
                    "contribution": Decimal("0"),
                    "status": s["status"],
                })
                continue

            # Missing = 0 (counted but zero contribution)
            earned = s["earned"] if s["status"] != "missing" else Decimal("0")
            if earned is None:
                earned = Decimal("0")

            contribution = self.calculate_component_contribution(
                earned, s["maximum"], s["weight"]
            )
            ratio = self.calculate_component_ratio(earned, s["maximum"])
            total += contribution
            counted += 1

            breakdown.append({
                "name": s.get("name", ""),
                "ratio": ratio.quantize(Decimal("0.00001"), rounding=ROUND_HALF_UP),
                "contribution": contribution,
                "status": s["status"],
            })

        final_total = total.quantize(self.precision, rounding=ROUND_HALF_UP)
        max_possible = Decimal("100")  # Weights sum to 100

        return {
            "total": final_total,
            "percentage": final_total,
            "mode": mode,
            "components_count": len(scores),
            "components_counted": counted,
            "components_excluded": excluded,
            "breakdown": breakdown,
        }

    def _calculate_points(self, scores: list[dict]) -> dict:
        """Cumulative points: Σ earned / Σ max × 100."""
        earned_total = Decimal("0")
        max_total = Decimal("0")
        counted = 0
        excluded = 0
        breakdown = []

        for s in scores:
            if s["status"] in ("excused", "exempt"):
                excluded += 1
                breakdown.append({
                    "name": s.get("name", ""),
                    "ratio": Decimal("0"),
                    "contribution": Decimal("0"),
                    "status": s["status"],
                })
                continue
            earned = s["earned"] if s["status"] != "missing" else Decimal("0")
            if earned is None:
                earned = Decimal("0")
            earned_total += earned
            max_total += s["maximum"]
            counted += 1
            ratio = self.calculate_component_ratio(earned, s["maximum"])
            breakdown.append({
                "name": s.get("name", ""),
                "ratio": ratio.quantize(Decimal("0.00001"), rounding=ROUND_HALF_UP),
                "contribution": earned,
                "status": s["status"],
            })

        percentage = Decimal("0")
        if max_total > 0:
            percentage = (earned_total / max_total * Decimal("100")).quantize(
                self.precision, rounding=ROUND_HALF_UP
            )
        return {
            "total": percentage,
            "percentage": percentage,
            "mode": "points",
            "points_earned": earned_total,
            "points_possible": max_total,
            "components_count": len(scores),
            "components_counted": counted,
            "components_excluded": excluded,
            "breakdown": breakdown,
        }

    @classmethod
    def from_scores_for_student(cls, course_offering_id: int, student_id: int,
                                mode: str | None = None) -> dict:
        """
        Convenience method: calculate total grade for a student
        in a course offering from ScoreEntry records.

        ``mode=None`` (the default) reads the offering's
        ``overall_grade_mode`` (E11) so every total honours the course
        setting; pass an explicit mode to override. Advanced Formula
        mode delegates to the gradebook service, which owns category /
        calculation-column resolution.
        """
        from django.apps import apps

        CourseOffering = apps.get_model("academic", "CourseOffering")
        offering = CourseOffering.objects.filter(
            pk=course_offering_id,
        ).select_related("course").first()
        if mode is None:
            mode = offering.overall_grade_mode if offering else "weighted"
        if offering is not None:
            from academic.services import gradebook_service

            # Automatic zeros materialise first so they count here too.
            from accounts.models import CustomUser

            student = CustomUser.objects.filter(pk=student_id).first()
            if student is not None:
                gradebook_service.apply_automatic_zeros(offering, student)
            if mode == "advanced":
                result = gradebook_service.calculate_student(
                    offering, student,
                ) if student is not None else {"total": Decimal("0")}
                return {
                    "total": result["total"],
                    "percentage": result["total"],
                    "mode": "advanced",
                    "formula_error": result.get("formula_error"),
                    "components_count": result.get("counted", 0),
                    "components_counted": result.get("counted", 0),
                    "components_excluded": 0,
                    "breakdown": [],
                }
        calculator = cls()
        entries = ScoreEntry.objects.filter(
            student_id=student_id,
            component__course_offering_id=course_offering_id,
        ).select_related("component")

        scores = [
            {
                "name": entry.component.name,
                "earned": entry.earned_score if entry.earned_score is not None else Decimal("0"),
                "maximum": entry.component.max_score,
                "weight": entry.component.weight,
                "status": entry.status,
            }
            for entry in entries
        ]

        result = calculator.calculate_total(
            scores, mode="points" if mode == "points" else "weighted",
        )
        if offering is not None and mode != "points":
            # Published calculation columns count in the total with
            # their weight (E12); unpublished ones never do.
            from academic.services import gradebook_service
            from accounts.models import CustomUser

            student = CustomUser.objects.filter(pk=student_id).first()
            if student is not None:
                calc = gradebook_service.calculate_student(offering, student)
                extra = sum(
                    (info["weight"] * Decimal(str(info["value"]))
                     for info in calc["calculation_columns"]
                     if info["is_published"] and info["value"] is not None),
                    Decimal("0"),
                )
                if extra:
                    result["total"] = (
                        result["total"] + extra
                    ).quantize(Decimal("1.00"), rounding=ROUND_HALF_UP)
                    result["percentage"] = result["total"]
        return result


# ---------------------------------------------------------------------------
# Grade Moderation & Publication
# ---------------------------------------------------------------------------

class GradeRecord(models.Model):
    """
    Published grade record for a student in a course offering.

    Once published, grades are frozen. Corrections create new GradeRecord
    versions with reference to the original — the original is never modified.

    Historical snapshots preserve the grading scale used at publication time.
    """

    STATE_CHOICES = [
        ("draft", "Draft"),
        ("pending_moderation", "Pending Moderation"),
        ("moderation_rejected", "Moderation Rejected"),
        ("published", "Published"),
        ("corrected", "Corrected — See Latest Version"),
    ]

    student = models.ForeignKey(
        "accounts.CustomUser", on_delete=models.CASCADE,
        related_name="grade_records",
    )
    course_offering = models.ForeignKey(
        "academic.CourseOffering", on_delete=models.CASCADE,
        related_name="grade_records",
    )
    total_score = models.DecimalField(max_digits=6, decimal_places=2)
    letter_grade = models.CharField(max_length=5, blank=True)

    # The grading scale used at publication time (denormalized for audit)
    grading_scale_name = models.CharField(max_length=100, blank=True)
    grading_scale_snapshot = models.JSONField(default=dict)

    # State and versioning
    state = models.CharField(max_length=30, choices=STATE_CHOICES, default="draft")
    version = models.PositiveIntegerField(default=1)

    # Correction tracking
    corrected_from = models.ForeignKey(
        "self", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="corrections",
        help_text="Original record this corrects",
    )
    correction_reason = models.TextField(blank=True)
    correction_authorized_by = models.ForeignKey(
        "accounts.CustomUser", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="grade_corrections_authorized",
    )

    # Calculation breakdown (stored at publication for audit)
    calculation_breakdown = models.JSONField(default=dict)

    published_at = models.DateTimeField(null=True, blank=True)
    published_by = models.ForeignKey(
        "accounts.CustomUser", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="grades_published",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("student", "course_offering", "version")]
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.student} — {self.course_offering}: {self.total_score}% ({self.letter_grade})"

    def save(self, *args, **kwargs):
        # Convert Decimal values in calculation_breakdown to float for JSONField
        if self.calculation_breakdown:
            self.calculation_breakdown = _decimal_to_float(self.calculation_breakdown)
        if self.grading_scale_snapshot:
            self.grading_scale_snapshot = _decimal_to_float(self.grading_scale_snapshot)
        super().save(*args, **kwargs)

    def publish(self, published_by, grading_scale=None):
        """Publish this grade record. Freezes the current state."""
        if self.state not in ("draft", "moderation_rejected"):
            raise ValidationError(
                f"Cannot publish grade in '{self.state}' state."
            )

        # Store grading scale snapshot for historical audit
        if grading_scale:
            self.grading_scale_name = grading_scale.name
            self.grading_scale_snapshot = {
                "id": grading_scale.id,
                "name": grading_scale.name,
                "scale_type": grading_scale.scale_type,
                "grades": [
                    {
                        "letter_grade": gp["letter_grade"],
                        "grade_point": str(gp["grade_point"]),
                        "min_percentage": str(gp["min_percentage"]),
                        "max_percentage": str(gp["max_percentage"]),
                    }
                    for gp in grading_scale.grade_points.values(
                        "letter_grade", "grade_point", "min_percentage", "max_percentage"
                    )
                ],
            }

        self.state = "published"
        self.published_by = published_by
        self.published_at = timezone.now()
        self.save()

        # A published grade is the evidence a GRADE_AVERAGE / GRADE_PUBLISHED
        # achievement reads, so the learner's awards are recomputed once this
        # publication commits. Best-effort and post-commit: see
        # achievements_service.after_learning_event.
        try:
            from academic.services.achievements_service import after_learning_event

            after_learning_event(
                offering_id=self.course_offering_id,
                student_ids=[self.student_id],
                reason="grade.published",
            )
        except Exception:  # noqa: BLE001 — awarding never blocks a publication
            logger.exception("achievement trigger failed for grade %s", self.pk)

        # §4.7 outbound event — best-effort: a webhook fault must never
        # roll back a publication that is already written. The payload is
        # the published contract in
        # ``docs/integrations/WEBHOOK-EVENT-CATALOG.md``.
        try:
            from connectors.dispatch import emit

            emit("grade.published", {
                "student_email": self.student.email,
                "course_code": self.course_offering.course.code,
                "grade": self.letter_grade,
            }, event_id=f"grade-{self.pk}")
        except Exception:  # noqa: BLE001 — outbound side effects never crash the write
            logger.exception("grade.published webhook emit failed")

    def correct(self, new_total_score, new_letter_grade, authorized_by, reason):
        """
        Create a correction: the original is marked as 'corrected' and a new
        version is created with a reference back to the original.
        """
        if self.state not in ("published", "corrected"):
            raise ValidationError(
                f"Cannot correct grade in '{self.state}' state. "
                "Only published or previously corrected grades can be corrected."
            )

        # Mark original as corrected
        self.state = "corrected"
        self.save()

        # Create new corrected version
        corrected = GradeRecord.objects.create(
            student=self.student,
            course_offering=self.course_offering,
            total_score=new_total_score,
            letter_grade=new_letter_grade,
            grading_scale_name=self.grading_scale_name,
            grading_scale_snapshot=self.grading_scale_snapshot,
            state="published",
            version=self.version + 1,
            corrected_from=self,
            correction_reason=reason,
            correction_authorized_by=authorized_by,
            calculation_breakdown=self.calculation_breakdown,
            published_by=authorized_by,
            published_at=timezone.now(),
        )
        return corrected
