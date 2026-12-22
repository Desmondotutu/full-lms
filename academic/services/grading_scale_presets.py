"""Grading-scale presets (P1 item 9 / audit E13).

One idempotent entry point, shared by ``seed_tenant_data`` and the
standalone ``seed_grading_scales`` command, so a fresh tenant and an
existing one converge on the same schemas:

* **Standard 4.0 Scale** (letter) — the institution default. Passing
  bands start at the TOE pass mark of 70: C (70-72.99) and above pass;
  C-, D+, D and F do not. (The seeded D band used to be marked passing
  at 60, contradicting the TOE 70 default.)
* **CBTA/DG 80% Scale** (pass/fail) — pass at 80, the CBTA/DG pass mark.
* **Competence Schema** (competence) — Competent at the TOE 70 default,
  Not Yet Competent below it.

Re-running updates the preset rows in place (``update_or_create`` keyed
on institution + scale name / scale + band label); it never duplicates
them, and it repairs bands seeded by older versions.
"""
from decimal import Decimal

from academic.models import GradePoint, GradingScale

# (label, grade_point, min %, max %, is_passing, sort_order)
LETTER_BANDS = [
    ("A", "4.00", "90.00", "100.00", True, 0),
    ("A-", "3.67", "87.00", "89.99", True, 1),
    ("B+", "3.33", "83.00", "86.99", True, 2),
    ("B", "3.00", "80.00", "82.99", True, 3),
    ("B-", "2.67", "77.00", "79.99", True, 4),
    ("C+", "2.33", "73.00", "76.99", True, 5),
    ("C", "2.00", "70.00", "72.99", True, 6),
    ("C-", "1.67", "67.00", "69.99", False, 7),
    ("D+", "1.33", "63.00", "66.99", False, 8),
    ("D", "1.00", "60.00", "62.99", False, 9),
    ("F", "0.00", "0.00", "59.99", False, 10),
]

CBTA_DG_BANDS = [
    ("Pass", "1.00", "80.00", "100.00", True, 0),
    ("Fail", "0.00", "0.00", "79.99", False, 1),
]

COMPETENCE_BANDS = [
    ("Competent", "1.00", "70.00", "100.00", True, 0),
    ("Not Yet Competent", "0.00", "0.00", "69.99", False, 1),
]

PRESETS = [
    {
        "key": "letter",
        "name": "Standard 4.0 Scale",
        "scale_type": "letter",
        "description": "Letter grades; passing from the TOE pass mark of 70%.",
        "is_default": True,
        "bands": LETTER_BANDS,
    },
    {
        "key": "cbta_dg",
        "name": "CBTA/DG 80% Scale",
        "scale_type": "pass_fail",
        "description": "CBTA/DG preset: pass at 80%.",
        "is_default": False,
        "bands": CBTA_DG_BANDS,
    },
    {
        "key": "competence",
        "name": "Competence Schema",
        "scale_type": "competence",
        "description": (
            "Competent / Not Yet Competent, competent from the TOE "
            "pass mark of 70%."
        ),
        "is_default": False,
        "bands": COMPETENCE_BANDS,
    },
]


def ensure_grading_scale_presets(institution):
    """Create/update the preset scales for ``institution`` (idempotent).

    Returns ``{preset_key: GradingScale}``.
    """
    scales = {}
    for preset in PRESETS:
        scale, _ = GradingScale.objects.update_or_create(
            institution=institution,
            name=preset["name"],
            defaults={
                "scale_type": preset["scale_type"],
                "description": preset["description"],
                "is_default": preset["is_default"],
            },
        )
        for label, gp, lo, hi, passing, order in preset["bands"]:
            GradePoint.objects.update_or_create(
                grading_scale=scale,
                letter_grade=label,
                defaults={
                    "grade_point": Decimal(gp),
                    "min_percentage": Decimal(lo),
                    "max_percentage": Decimal(hi),
                    "is_passing": passing,
                    "sort_order": order,
                },
            )
        scales[preset["key"]] = scale
    return scales
