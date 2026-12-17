"""
Printable PDF rendering for per-assessment results (reportlab).

Renders the ``aviatolms-assessment-result/1`` document built by
``assessment.services.assessment_result_service`` — the §5.1
"Per-Assessment Result" matrix row (assessment name, score, rubric
breakdown, feedback, attempt history). The row specifies PDF and JSON
only: no CSV, because the result is a narrative document (marker
comments span paragraphs) rather than a spreadsheet extract.

Styles, table helpers and the paginating NumberedCanvas come from
``academic.services.education_record_pdf`` so every printable document
on the platform is laid out and footed identically — one place to fix
a layout or accessibility bug instead of three.
"""

from __future__ import annotations

import io

from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import (
    BaseDocTemplate,
    Frame,
    PageTemplate,
    Paragraph,
    Spacer,
)

from academic.services.education_record_pdf import (
    CONFIDENTIAL,
    MARGIN,
    PAGE_SIZE,
    NumberedCanvas,
    _empty,
    _esc,
    _fmt_dt,
    _kv_table,
    _table,
)


def _styles():
    """Style set built lazily so colour imports stay local."""
    from reportlab.lib import colors

    navy = colors.HexColor("#1F3A5F")
    steel = colors.HexColor("#3D5A80")
    muted = colors.HexColor("#5A6577")
    return {
        "title": ParagraphStyle(
            "res-title",
            fontName="Helvetica-Bold",
            fontSize=19,
            leading=23,
            textColor=navy,
            spaceAfter=2,
        ),
        "subtitle": ParagraphStyle(
            "res-subtitle",
            fontName="Helvetica",
            fontSize=10.5,
            leading=14,
            textColor=steel,
            spaceAfter=2,
        ),
        "generated": ParagraphStyle(
            "res-generated",
            fontName="Helvetica",
            fontSize=8.5,
            leading=11,
            textColor=muted,
            spaceAfter=10,
        ),
        "h2": ParagraphStyle(
            "res-h2",
            fontName="Helvetica-Bold",
            fontSize=12,
            leading=15,
            textColor=navy,
            spaceBefore=14,
            spaceAfter=5,
            keepWithNext=True,
        ),
        "note": ParagraphStyle(
            "res-note",
            fontName="Helvetica-Oblique",
            fontSize=8.5,
            leading=11,
            textColor=muted,
            spaceBefore=3,
            spaceAfter=6,
        ),
    }


def _pct(percentage) -> str:
    return f"{percentage}%" if percentage not in (None, "") else "—"


def _header_flow(document, s) -> list:
    assessment = document["assessment"]
    student = document["student"]
    result = document["result"]
    passed = result["passed"]
    outcome = "Pass" if passed is True else "Fail" if passed is False else "Not graded"
    return [
        Paragraph("Assessment Result", s["title"]),
        Paragraph("AviatoLMS — Per-Assessment Result (FERPA record)", s["subtitle"]),
        Paragraph(f"Generated {_fmt_dt(document.get('generated_at')) or ''}", s["generated"]),
        Spacer(1, 4),
        Paragraph("Assessment", s["h2"]),
        _kv_table(
            [
                ("Assessment", assessment["title"]),
                (
                    "Course",
                    f"{assessment['course_code']} — "
                    f"{assessment['course_title']} "
                    f"(§{assessment['section']})",
                ),
                ("Term", assessment["term"]),
                ("Total points", assessment["total_points"]),
            ]
        ),
        Paragraph("Student & Outcome", s["h2"]),
        _kv_table(
            [
                ("Student", student["full_name"]),
                ("Email", student["email"]),
                (
                    "Attempt",
                    f"#{document['attempt']['attempt_number']} ({document['attempt']['status']})",
                ),
                ("Score", f"{result['total_score'] or '—'} / {assessment['total_points']}"),
                ("Percentage", _pct(result["percentage"])),
                ("Result", outcome),
                ("Submitted", _fmt_dt(document["attempt"]["submitted_at"])),
            ]
        ),
    ]


def _questions_flow(document, s) -> list:
    questions = document.get("questions", [])
    if not questions:
        return [
            Paragraph("Question Detail", s["h2"]),
            _empty("No answered questions on this attempt."),
        ]
    out = [Paragraph("Question Detail", s["h2"])]
    result = document["result"]
    if result["unmarked_objective_questions"]:
        out.append(
            Paragraph(
                f"{result['unmarked_objective_questions']} question(s) carry no "
                "per-question score (objective items score into the total only).",
                s["note"],
            )
        )

    for index, row in enumerate(questions, start=1):
        # Question titles, stems and marker comments are author/marker
        # free text: escape before Paragraph, or reportlab swallows
        # ``<i>R&D</i>`` as markup and silently corrupts the record.
        title = _esc(row["title"])
        heading = (
            f"{index}. {title}" if row["marked"] else f"{index}. {title} (not separately marked)"
        )
        out.append(Paragraph(heading, s["h2"]))
        score_line = (
            f"Score: {row['earned_score']} / {row['max_score']}"
            if row["earned_score"] is not None
            else "Score: — (no individual marking)"
        )
        out.append(
            Paragraph(
                f"{score_line} · {row['question_type']} · "
                f"points available: {row['points_available']} · "
                f"time: {row['time_spent_seconds']}s",
                s["note"],
            )
        )
        if row["stem"]:
            out.append(Paragraph(_esc(row["stem"]), _body(s)))
        if row["rubric_breakdown"]:
            out.append(
                _table(
                    ["Criterion", "Earned", "Max"],
                    [
                        [b["criterion"], b["earned"], b["max"] if b["max"] is not None else "—"]
                        for b in row["rubric_breakdown"]
                    ],
                    [3.6, 1.1, 1.1],
                )
            )
        if row["feedback"]:
            out.append(Paragraph("Marker feedback", s["h2"]))
            out.append(Paragraph(_esc(row["feedback"]), _body(s)))
        if row["inline_comments"]:
            out.append(_inline_comments(row["inline_comments"], s))
        if row.get("secondary_marking"):
            second = row["secondary_marking"]
            out.append(
                Paragraph(
                    f"Second marker: {_esc(second['earned_score'])} "
                    f"({_esc(second['marker'])})"
                    + (
                        " — discrepancy flagged for moderation"
                        if second["discrepancy_flagged"]
                        else ""
                    ),
                    s["note"],
                )
            )
    return out


def _body(s):
    return ParagraphStyle(
        "res-body",
        fontName="Helvetica",
        fontSize=9,
        leading=12,
        spaceBefore=2,
        spaceAfter=4,
    )


def _inline_comments(comments, s):
    """Inline comments are {position: text} or a list of them."""
    if isinstance(comments, dict):
        pairs = list(comments.items())
    elif isinstance(comments, list):
        pairs = [
            (c.get("position", c.get("index", i)), c.get("text", ""))
            for i, c in enumerate(comments)
            if isinstance(c, dict)
        ]
    else:
        pairs = []
    if not pairs:
        return Spacer(1, 0)
    rows = [[f"at {position}", text] for position, text in pairs]
    return _table(["Position", "Comment"], rows, [1.2, 4.6])


def _history_flow(document, s) -> list:
    history = document.get("attempt_history", [])
    out = [
        Paragraph("Attempt History", s["h2"]),
        _table(
            ["#", "Status", "Started", "Submitted", "Time", "Score", "%", "Pass"],
            [
                [
                    h["attempt_number"],
                    h["status"],
                    _fmt_dt(h["started_at"]),
                    _fmt_dt(h["submitted_at"]),
                    f"{h['time_spent_seconds']}s",
                    h["total_score"] or "—",
                    _pct(h["percentage"]),
                    ("yes" if h["passed"] is True else "no" if h["passed"] is False else "—"),
                ]
                for h in history
            ],
            [0.3, 0.85, 1.05, 1.05, 0.6, 0.6, 0.55, 0.45],
        ),
    ]

    moderation = document.get("moderation", [])
    if moderation:
        out.append(Paragraph("Moderation Actions", s["h2"]))
        out.append(
            _table(
                ["Answer", "Action", "Moderator", "Before", "After", "Reason"],
                [
                    [
                        m["answer_id"],
                        m["action"],
                        m["moderator"] or "—",
                        m["score_before"] or "—",
                        m["score_after"] or "—",
                        m["reason"],
                    ]
                    for m in moderation
                ],
                [0.55, 0.8, 1.2, 0.6, 0.6, 2.1],
            )
        )

    appeals = document.get("appeals", [])
    if appeals:
        out.append(Paragraph("Grade Appeals", s["h2"]))
        out.append(
            _table(
                ["Status", "Raised", "Original", "Revised", "Reviewed by", "Notes"],
                [
                    [
                        a["status"],
                        _fmt_dt(a["created_at"]),
                        a["original_score"] or "—",
                        a["revised_score"] or "—",
                        a["reviewed_by"] or "—",
                        a["review_notes"] or "—",
                    ]
                    for a in appeals
                ],
                [0.8, 1.0, 0.65, 0.65, 1.2, 1.6],
            )
        )
    return out


def render_assessment_result_pdf(document: dict, canvasmaker=None) -> bytes:
    """Render a per-assessment result document dict as PDF bytes.

    Pure function over the document — no DB access, so it is
    unit-testable with a fabricated dict (including one carrying
    adversarial markup, which the shared cell escaper neutralises).
    """
    s = _styles()
    story = [
        *_header_flow(document, s),
        *_questions_flow(document, s),
        *_history_flow(document, s),
        Spacer(1, 14),
        Paragraph(document.get("redaction_notice", ""), s["note"]),
        Paragraph(CONFIDENTIAL, s["note"]),
    ]

    buffer = io.BytesIO()
    doc = BaseDocTemplate(
        buffer,
        pagesize=PAGE_SIZE,
        leftMargin=MARGIN,
        rightMargin=MARGIN,
        topMargin=MARGIN,
        bottomMargin=0.85 * inch,
        title="Assessment Result — {}".format(
            document.get("assessment", {}).get("title", "")
        ).strip(),
        author="AviatoLMS LMS",
        subject="Per-assessment result (FERPA protected)",
    )
    frame = Frame(
        doc.leftMargin,
        doc.bottomMargin,
        doc.width,
        doc.height,
        id="main",
    )
    doc.addPageTemplates([PageTemplate(id="page", frames=[frame])])
    doc.build(story, canvasmaker=canvasmaker or NumberedCanvas)
    return buffer.getvalue()
