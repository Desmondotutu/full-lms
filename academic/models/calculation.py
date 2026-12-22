"""
Calculation columns — custom weighted formulas in the gradebook
(Blackboard parity row #67 / E12).

A CalculationColumn belongs to an offering and computes a value per
student from other columns using a safe formula (see
academic.services.gradebook_formula). References are component names
``[Midterm]``, component ids ``{12}`` or category names ``[Homework]``;
each resolves to a ratio (earned/max or category percentage, 0–1).
Example: ``"AVG([Quiz 1], [Quiz 2]) * 0.3"``.

``is_published`` is honoured everywhere: a published column is displayed
in the gradebook grid and the student report and counts in the overall
total with its ``weight``; an unpublished column is staff-only and is
excluded from totals.
"""
from django.db import models
from django.core.exceptions import ValidationError

from academic.services.gradebook_formula import validate_formula


class CalculationColumn(models.Model):
    """A formula-driven gradebook column for one offering."""

    offering = models.ForeignKey(
        "academic.CourseOffering", on_delete=models.CASCADE,
        related_name="calculation_columns",
    )
    name = models.CharField(max_length=255)
    formula = models.TextField(
        help_text="e.g. \"[Midterm] * 0.4 + [Final] * 0.6\" — references are "
                  "component/category names in brackets or {component_id}. "
                  "Values are ratios (0–1); AVG/MIN/MAX/SUM are available.",
    )
    is_published = models.BooleanField(default=False)
    # Weight in the overall total when published (same scale as component
    # weights). 0 = displayed but does not move the total.
    weight = models.DecimalField(max_digits=7, decimal_places=2, default=0)
    created_by = models.ForeignKey(
        "accounts.CustomUser", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="calculation_columns_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["offering", "name"]
        unique_together = [("offering", "name")]

    def __str__(self):
        return f"{self.offering} — {self.name}"

    def known_refs(self) -> set[str]:
        """Reference strings that resolve in this offering."""
        from academic.models.gradebook import AssessmentComponent, GradeCategory

        refs: set[str] = set()
        if not self.offering_id:
            return refs
        for comp_id, name in AssessmentComponent.objects.filter(
            course_offering_id=self.offering_id,
        ).values_list("id", "name"):
            refs.add(name)
            refs.add(str(comp_id))
        refs.update(
            GradeCategory.objects.filter(
                course_offering_id=self.offering_id,
            ).values_list("name", flat=True)
        )
        return refs

    def clean(self, *, sample_values: dict | None = None):
        """Validate the formula at save time.

        Unknown names/ids are rejected (no silent 0), ``[A] / [B]`` is
        accepted (validation never evaluates with zero denominators),
        and only AVG/MIN/MAX/SUM functions are allowed. ``sample_values``
        is kept for backwards compatibility and ignored.
        """
        if self.weight is not None and self.weight < 0:
            raise ValidationError({"weight": "Weight cannot be negative."})
        if self.offering_id:
            validate_formula(self.formula or "", self.known_refs())
        else:
            # No offering yet: syntax/function check only.
            from academic.services.gradebook_formula import formula_references

            validate_formula(
                self.formula or "", set(formula_references(self.formula or "")),
            )

    def compute_for_student(self, student) -> float | None:
        """
        Evaluate the formula for one student.

        Item references resolve to the student's ratio (empty/ungraded
        items count as an explicit 0), category references to the
        category percentage ratio. An unresolvable reference raises
        ValidationError instead of silently counting as 0. Returns None
        when the student has no scores at all in the offering.
        """
        from academic.services import gradebook_service

        return gradebook_service.calculation_value_for_student(self, student)
