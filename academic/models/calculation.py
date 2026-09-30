"""
Calculation columns — custom weighted formulas in the gradebook
(Blackboard parity row #67).

A CalculationColumn belongs to an offering and computes a value per
student from other columns' ScoreEntry ratios using a safe formula
(see academic.services.gradebook_formula). Example:
    "([Midterm] + [Final]) / 2 * 0.3"
"""
from django.db import models
from django.core.exceptions import ValidationError

from academic.services.gradebook_formula import safe_eval


class CalculationColumn(models.Model):
    """A formula-driven gradebook column for one offering."""

    offering = models.ForeignKey(
        "academic.CourseOffering", on_delete=models.CASCADE,
        related_name="calculation_columns",
    )
    name = models.CharField(max_length=255)
    formula = models.TextField(
        help_text="e.g. \"[Midterm] * 0.4 + [Final] * 0.6\" — references are "
                  "component names in brackets. Values are each component's "
                  "ratio (earned/max, 0–1).",
    )
    is_published = models.BooleanField(default=False)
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

    def clean(self, *, sample_values: dict | None = None):
        """Validate syntax at save time using sample or zero values."""
        # Extract referenced names for a smoke evaluation
        import re
        refs = re.findall(r"\[([^\[\]]+)\]|\{(\d+)\}", self.formula or "")
        names = [a or b for a, b in refs]
        values = sample_values or {n: 0 for n in names}
        missing = [n for n in names if n not in values]
        if missing:
            raise ValidationError(
                f"Unknown column reference(s): {', '.join(missing)}"
            )
        try:
            safe_eval(self.formula, values)
        except ValidationError as exc:
            raise ValidationError(f"Invalid formula: {exc.messages}")

    def compute_for_student(self, student) -> float | None:
        """
        Evaluate the formula for one student. Missing component scores
        count as 0 (Blackboard treats unreleased items as 0 in calc cols).
        Returns None when the student has no scores at all.
        """
        import re
        from academic.models.gradebook import ScoreEntry

        refs = re.findall(r"\[([^\[\]]+)\]|\{(\d+)\}", self.formula or "")
        names = [a or b for a, b in refs]
        if not names:
            return None
        entries = ScoreEntry.objects.filter(
            student=student,
            component__course_offering=self.offering,
            component__name__in=names,
        ).select_related("component")
        values = {}
        has_any = False
        for entry in entries:
            has_any = True
            if entry.earned_score is not None:
                ratio = float(entry.earned_score) / float(
                    entry.component.max_score or 1
                )
            else:
                ratio = 0.0
            values[entry.component.name] = ratio
        for name in names:
            values.setdefault(name, 0)
        if not has_any:
            return None
        return safe_eval(self.formula, values)
