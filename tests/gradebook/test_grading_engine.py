"""
QA-GATE-2.2: Grade calculation golden-data tests and property-based tests.

Golden datasets with known inputs and outputs verified by the academic
product owner. Edge cases: zero weights, all-excused, mixed missing,
and boundary values at 0% and 100%.
"""

from decimal import Decimal

import pytest

from academic.models.gradebook import GradeCalculator

# ---------------------------------------------------------------------------
# Golden data: standard case (from roadmap formula)
# Midterm 30%, Final 40%, Homework 20%, Participation 10%
# Student scores: 85/100 midterm, 92/100 final, 78/100 homework, 95/100 part.
# Expected: 0.85×30 + 0.92×40 + 0.78×20 + 0.95×10 = 25.5+36.8+15.6+9.5 = 87.40
# ---------------------------------------------------------------------------

STANDARD_SCORES = [
    {
        "name": "Midterm",
        "earned": Decimal("85"),
        "maximum": Decimal("100"),
        "weight": Decimal("30"),
        "status": "graded",
    },
    {
        "name": "Final",
        "earned": Decimal("92"),
        "maximum": Decimal("100"),
        "weight": Decimal("40"),
        "status": "graded",
    },
    {
        "name": "Homework",
        "earned": Decimal("78"),
        "maximum": Decimal("100"),
        "weight": Decimal("20"),
        "status": "graded",
    },
    {
        "name": "Participation",
        "earned": Decimal("95"),
        "maximum": Decimal("100"),
        "weight": Decimal("10"),
        "status": "graded",
    },
]

EXPECTED_STANDARD_TOTAL = Decimal("87.40")


# ---------------------------------------------------------------------------
# Golden data: perfect score
# 100 on everything
# ---------------------------------------------------------------------------

PERFECT_SCORES = [
    {
        "name": "Exam",
        "earned": Decimal("100"),
        "maximum": Decimal("100"),
        "weight": Decimal("50"),
        "status": "graded",
    },
    {
        "name": "Project",
        "earned": Decimal("100"),
        "maximum": Decimal("100"),
        "weight": Decimal("50"),
        "status": "graded",
    },
]

EXPECTED_PERFECT_TOTAL = Decimal("100.00")


# ---------------------------------------------------------------------------
# Golden data: zero score
# ---------------------------------------------------------------------------

ZERO_SCORES = [
    {
        "name": "Exam",
        "earned": Decimal("0"),
        "maximum": Decimal("100"),
        "weight": Decimal("60"),
        "status": "graded",
    },
    {
        "name": "Project",
        "earned": Decimal("0"),
        "maximum": Decimal("100"),
        "weight": Decimal("40"),
        "status": "graded",
    },
]

EXPECTED_ZERO_TOTAL = Decimal("0.00")


# ---------------------------------------------------------------------------
# Golden data: mixed missing and excused
#   Midterm 30%: 80/100 graded
#   Final   40%: excused (excluded)
#   HW      20%: missing (earned=0)
#   Part    10%: 90/100 graded
#
# Counted components: 30+20+10 = 60% total weight
# But weights sum to 100 — excused is dropped, missing=0
# Expected: (80/100 × 30) + (0/100 × 20) + (90/100 × 10)
#          = 24.0 + 0 + 9.0 = 33.00
# ---------------------------------------------------------------------------

MIXED_STATUS_SCORES = [
    {
        "name": "Midterm",
        "earned": Decimal("80"),
        "maximum": Decimal("100"),
        "weight": Decimal("30"),
        "status": "graded",
    },
    {
        "name": "Final",
        "earned": None,
        "maximum": Decimal("100"),
        "weight": Decimal("40"),
        "status": "excused",
    },
    {
        "name": "Homework",
        "earned": None,
        "maximum": Decimal("100"),
        "weight": Decimal("20"),
        "status": "missing",
    },
    {
        "name": "Participation",
        "earned": Decimal("90"),
        "maximum": Decimal("100"),
        "weight": Decimal("10"),
        "status": "graded",
    },
]

EXPECTED_MIXED_TOTAL = Decimal("33.00")


# ---------------------------------------------------------------------------
# Golden data: all excused/exempt — student withdrew from course
# Everything is excused or exempt.
# Expected: 0 (no components to count)
# ---------------------------------------------------------------------------

ALL_EXCUSED_SCORES = [
    {
        "name": "Midterm",
        "earned": None,
        "maximum": Decimal("100"),
        "weight": Decimal("30"),
        "status": "excused",
    },
    {
        "name": "Final",
        "earned": None,
        "maximum": Decimal("100"),
        "weight": Decimal("40"),
        "status": "exempt",
    },
    {
        "name": "Homework",
        "earned": None,
        "maximum": Decimal("100"),
        "weight": Decimal("30"),
        "status": "excused",
    },
]

EXPECTED_ALL_EXCUSED_TOTAL = Decimal("0.00")


# ---------------------------------------------------------------------------
# Golden data: weights don't sum to 100 (partial grading period)
# Only midterm (30%) and homework (20%) graded so far.
# Midterm 88/100 (30%), Homework 95/100 (20%) — weights sum to 50, not 100.
#
# Expected: 0.88×30 + 0.95×20 = 26.4 + 19.0 = 45.40
# ---------------------------------------------------------------------------

PARTIAL_WEIGHT_SCORES = [
    {
        "name": "Midterm",
        "earned": Decimal("88"),
        "maximum": Decimal("100"),
        "weight": Decimal("30"),
        "status": "graded",
    },
    {
        "name": "Homework",
        "earned": Decimal("95"),
        "maximum": Decimal("100"),
        "weight": Decimal("20"),
        "status": "graded",
    },
]

EXPECTED_PARTIAL_TOTAL = Decimal("45.40")


# ---------------------------------------------------------------------------
# Golden data: different max scores
# Quiz 1: 8/10 (20%), Quiz 2: 14/15 (30%), Presentation: 18/20 (15%)
# Expected: (8/10×20) + (14/15×30) + (18/20×15)
#          = 16.0 + 28.0 + 13.5 = 57.50
# ---------------------------------------------------------------------------

VARIED_MAX_SCORES = [
    {
        "name": "Quiz 1",
        "earned": Decimal("8"),
        "maximum": Decimal("10"),
        "weight": Decimal("20"),
        "status": "graded",
    },
    {
        "name": "Quiz 2",
        "earned": Decimal("14"),
        "maximum": Decimal("15"),
        "weight": Decimal("30"),
        "status": "graded",
    },
    {
        "name": "Presentation",
        "earned": Decimal("18"),
        "maximum": Decimal("20"),
        "weight": Decimal("15"),
        "status": "graded",
    },
]

EXPECTED_VARIED_MAX_TOTAL = Decimal("57.50")


# ============================================================================
# Tests
# ============================================================================


@pytest.fixture
def calculator():
    return GradeCalculator(precision=2)


class TestGoldenData:
    """Verify grade calculations against SME-approved golden datasets."""

    @pytest.mark.parametrize(
        "scores,expected",
        [
            (STANDARD_SCORES, EXPECTED_STANDARD_TOTAL),
            (PERFECT_SCORES, EXPECTED_PERFECT_TOTAL),
            (ZERO_SCORES, EXPECTED_ZERO_TOTAL),
            (MIXED_STATUS_SCORES, EXPECTED_MIXED_TOTAL),
            (ALL_EXCUSED_SCORES, EXPECTED_ALL_EXCUSED_TOTAL),
            (PARTIAL_WEIGHT_SCORES, EXPECTED_PARTIAL_TOTAL),
            (VARIED_MAX_SCORES, EXPECTED_VARIED_MAX_TOTAL),
        ],
    )
    def test_golden_data(self, calculator, scores, expected):
        """Every golden dataset must produce the exact expected total."""
        result = calculator.calculate_total(scores)
        error_msg = (
            f"GOLDEN DATA FAILURE:\n"
            f"  Scores: {scores}\n"
            f"  Expected: {expected}\n"
            f"  Got: {result['total']}\n"
            f"  Breakdown: {result['breakdown']}"
        )
        assert result["total"] == expected, error_msg


class TestPropertyBased:
    """Property-based tests for distributive and commutative grade properties."""

    def test_100_percent_when_all_max_scores(self, calculator):
        """If all components have earned=max, total must be 100 (assuming weights sum to 100)."""
        scores = [
            {
                "name": "A",
                "earned": Decimal("50"),
                "maximum": Decimal("50"),
                "weight": Decimal("40"),
                "status": "graded",
            },
            {
                "name": "B",
                "earned": Decimal("100"),
                "maximum": Decimal("100"),
                "weight": Decimal("60"),
                "status": "graded",
            },
        ]
        result = calculator.calculate_total(scores)
        assert result["total"] == Decimal("100.00"), f"Expected 100, got {result['total']}"

    def test_total_never_exceeds_100(self, calculator):
        """Total can never exceed 100% when weights sum ≤ 100."""
        scores = [
            {
                "name": "A",
                "earned": Decimal("999"),
                "maximum": Decimal("100"),
                "weight": Decimal("50"),
                "status": "graded",
            },
            {
                "name": "B",
                "earned": Decimal("999"),
                "maximum": Decimal("100"),
                "weight": Decimal("50"),
                "status": "graded",
            },
        ]
        result = calculator.calculate_total(scores)
        assert result["total"] <= Decimal("100.00"), f"Total {result['total']} exceeds 100"

    def test_zero_maximum_handled_gracefully(self, calculator):
        """Zero max score produces 0 contribution, not division by zero."""
        scores = [
            {
                "name": "Broken",
                "earned": Decimal("0"),
                "maximum": Decimal("0"),
                "weight": Decimal("100"),
                "status": "graded",
            },
        ]
        result = calculator.calculate_total(scores)
        assert result["total"] == Decimal("0.00")

    def test_excused_components_excluded(self, calculator):
        """Excused components must not affect the total."""
        # With the exam: 100%
        scores_with = [
            {
                "name": "Exam",
                "earned": Decimal("100"),
                "maximum": Decimal("100"),
                "weight": Decimal("100"),
                "status": "graded",
            },
        ]
        result_with = calculator.calculate_total(scores_with)

        # With excused component added — same total
        scores_with_excused = [
            {
                "name": "Exam",
                "earned": Decimal("100"),
                "maximum": Decimal("100"),
                "weight": Decimal("100"),
                "status": "graded",
            },
            {
                "name": "Extra Credit",
                "earned": Decimal("0"),
                "maximum": Decimal("100"),
                "weight": Decimal("10"),
                "status": "excused",
            },
        ]
        result_with_excused = calculator.calculate_total(scores_with_excused)
        assert result_with["total"] == result_with_excused["total"]

    def test_missing_equals_zero_contribution(self, calculator):
        """Missing components contribute exactly 0 to the total."""
        scores = [
            {
                "name": "Exam",
                "earned": None,
                "maximum": Decimal("100"),
                "weight": Decimal("50"),
                "status": "missing",
            },
            {
                "name": "Project",
                "earned": Decimal("100"),
                "maximum": Decimal("100"),
                "weight": Decimal("50"),
                "status": "graded",
            },
        ]
        result = calculator.calculate_total(scores)
        assert result["total"] == Decimal("50.00"), f"Expected 50.00, got {result['total']}"

    def test_component_order_does_not_matter(self, calculator):
        """Grade total must be the same regardless of component order."""
        scores_order_a = [
            {
                "name": "A",
                "earned": Decimal("80"),
                "maximum": Decimal("100"),
                "weight": Decimal("50"),
                "status": "graded",
            },
            {
                "name": "B",
                "earned": Decimal("90"),
                "maximum": Decimal("100"),
                "weight": Decimal("50"),
                "status": "graded",
            },
        ]
        scores_order_b = [
            {
                "name": "B",
                "earned": Decimal("90"),
                "maximum": Decimal("100"),
                "weight": Decimal("50"),
                "status": "graded",
            },
            {
                "name": "A",
                "earned": Decimal("80"),
                "maximum": Decimal("100"),
                "weight": Decimal("50"),
                "status": "graded",
            },
        ]
        assert (
            calculator.calculate_total(scores_order_a)["total"]
            == calculator.calculate_total(scores_order_b)["total"]
        )


class TestRounding:
    """Verify documented rounding rules."""

    def test_rounds_half_up(self, calculator):
        """ROUND_HALF_UP: 85.555 → 85.56, 85.554 → 85.55"""
        scores = [
            {
                "name": "A",
                "earned": Decimal("85.555"),
                "maximum": Decimal("100"),
                "weight": Decimal("100"),
                "status": "graded",
            },
        ]
        result = calculator.calculate_total(scores)
        assert result["total"] == Decimal("85.56"), f"Expected 85.56, got {result['total']}"

    def test_rounds_down_for_less_than_half(self, calculator):
        scores = [
            {
                "name": "A",
                "earned": Decimal("85.554"),
                "maximum": Decimal("100"),
                "weight": Decimal("100"),
                "status": "graded",
            },
        ]
        result = calculator.calculate_total(scores)
        assert result["total"] == Decimal("85.55"), f"Expected 85.55, got {result['total']}"

    def test_custom_precision(self):
        """3dp precision rounds accordingly."""
        calc = GradeCalculator(precision=3)
        scores = [
            {
                "name": "A",
                "earned": Decimal("85.5555"),
                "maximum": Decimal("100"),
                "weight": Decimal("100"),
                "status": "graded",
            },
        ]
        result = calc.calculate_total(scores)
        assert result["total"] == Decimal("85.556")


class TestComponentCalculations:
    """Unit tests for individual calculation methods."""

    def test_component_ratio(self, calculator):
        assert calculator.calculate_component_ratio(Decimal("85"), Decimal("100")) == Decimal(
            "0.85"
        )
        assert calculator.calculate_component_ratio(Decimal("0"), Decimal("100")) == Decimal("0")
        assert calculator.calculate_component_ratio(Decimal("100"), Decimal("100")) == Decimal("1")

    def test_component_ratio_clamped_at_1(self, calculator):
        """Extra credit (>100%) is clamped to 1.0."""
        assert calculator.calculate_component_ratio(Decimal("120"), Decimal("100")) == Decimal("1")

    def test_component_ratio_zero_max(self, calculator):
        assert calculator.calculate_component_ratio(Decimal("100"), Decimal("0")) == Decimal("0")

    def test_component_contribution(self, calculator):
        contrib = calculator.calculate_component_contribution(
            Decimal("85"), Decimal("100"), Decimal("30")
        )
        assert contrib == Decimal("25.5")

    def test_ratio_is_always_between_0_and_1(self, calculator):
        """Property: ratio(earned, max) in [0, 1] for all non-negative inputs."""
        import random

        for _ in range(100):
            earned = Decimal(str(random.randint(0, 1000)))
            maximum = Decimal(str(random.randint(1, 1000)))  # Avoid zero
            ratio = calculator.calculate_component_ratio(earned, maximum)
            assert Decimal("0") <= ratio <= Decimal("1"), f"{earned}/{maximum} = {ratio}"
