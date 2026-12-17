"""
Printable PDF rendering for education records (reportlab).

Renders the ``aviatolms-education-record/1`` document assembled by
``academic.services.education_record_service.build_education_record``
as a paginated, printable PDF (docs/lms-upgrade/Unified_System_Upgrade.md,
PART V "Transcript & Attendance Printing/Export").

reportlab (not weasyprint) is deliberate: weasyprint segfaults in the
WSL dev environment, while reportlab is pure-Python and renders reliably
here. The renderer is a pure function over the document dict — no DB
access — so it is unit-testable with a fabricated document.

Layout: title block, student information, academic summary (GPA,
credits), transcript, full grade history (audit trail), assessment
submissions, attendance (summary + session detail), submission receipts,
and a FERPA confidentiality notice. Every page carries a "Page X of Y"
footer (NumberedCanvas two-pass numbering) with the confidentiality line.
"""

from __future__ import annotations

import html
import io

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import inch
from reportlab.pdfgen import canvas as pdf_canvas
from reportlab.platypus import (
    BaseDocTemplate,
    Frame,
    PageTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)

PAGE_SIZE = letter
MARGIN = 0.75 * inch
CONTENT_WIDTH = PAGE_SIZE[0] - 2 * MARGIN

NAVY = colors.HexColor("#1F3A5F")
STEEL = colors.HexColor("#3D5A80")
ROW_TINT = colors.HexColor("#EDF1F7")
GRID = colors.HexColor("#9AA7B8")
INK = colors.HexColor("#1A1A1A")
MUTED = colors.HexColor("#5A6577")

CONFIDENTIAL = (
    "CONFIDENTIAL — Contains personally identifiable information from the "
    "student's education record, protected under FERPA (20 U.S.C. §1232g). "
    "Do not redistribute without the student's written consent."
)

# ── Styles ─────────────────────────────────────────────
_TITLE = ParagraphStyle(
    "er-title",
    fontName="Helvetica-Bold",
    fontSize=19,
    leading=23,
    textColor=NAVY,
    spaceAfter=2,
)
_SUBTITLE = ParagraphStyle(
    "er-subtitle",
    fontName="Helvetica",
    fontSize=10.5,
    leading=14,
    textColor=STEEL,
    spaceAfter=2,
)
_GENERATED = ParagraphStyle(
    "er-generated",
    fontName="Helvetica",
    fontSize=8.5,
    leading=11,
    textColor=MUTED,
    spaceAfter=10,
)
_H2 = ParagraphStyle(
    "er-h2",
    fontName="Helvetica-Bold",
    fontSize=12,
    leading=15,
    textColor=NAVY,
    spaceBefore=14,
    spaceAfter=5,
    keepWithNext=True,
)
_NOTE = ParagraphStyle(
    "er-note",
    fontName="Helvetica-Oblique",
    fontSize=8.5,
    leading=11,
    textColor=MUTED,
    spaceBefore=3,
    spaceAfter=6,
)
_EMPTY = ParagraphStyle(
    "er-empty",
    fontName="Helvetica-Oblique",
    fontSize=9,
    leading=12,
    textColor=MUTED,
    spaceBefore=2,
    spaceAfter=6,
)
_CELL = ParagraphStyle(
    "er-cell",
    fontName="Helvetica",
    fontSize=8,
    leading=10,
    textColor=INK,
)
_CELL_HEADER = ParagraphStyle(
    "er-cell-header",
    fontName="Helvetica-Bold",
    fontSize=8,
    leading=10,
    textColor=colors.white,
)


class NumberedCanvas(pdf_canvas.Canvas):
    """Canvas that draws "Page X of Y" footers in a second pass.

    The total is only known after every page is laid out, so each page's
    state is deferred and replayed in save() with the final count.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._saved_page_states = []

    def showPage(self):
        self._saved_page_states.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        total = len(self._saved_page_states)
        for state in self._saved_page_states:
            self.__dict__.update(state)
            self._draw_footer(total)
            super().showPage()
        super().save()

    def _draw_footer(self, total: int):
        self.saveState()
        self.setFont("Helvetica", 7.5)
        self.setFillColor(MUTED)
        y = 0.5 * inch
        self.drawString(MARGIN, y, CONFIDENTIAL)
        self.drawRightString(
            PAGE_SIZE[0] - MARGIN,
            y,
            f"Page {self._pageNumber} of {total}",
        )
        self.setStrokeColor(GRID)
        self.setLineWidth(0.4)
        self.line(MARGIN, y + 9, PAGE_SIZE[0] - MARGIN, y + 9)
        self.restoreState()


# ── Helpers ────────────────────────────────────────────
def _esc(value) -> str:
    """Escape cell text for Paragraph markup; blank → em dash."""
    if value is None or value == "":
        return "—"
    return html.escape(str(value), quote=False)


def _fmt_dt(iso: str | None) -> str:
    """'2026-10-30T10:30:00' → '2026-10-30 10:30'."""
    if not iso:
        return None
    return iso.replace("T", " ")[:16]


def _table(headers: list[str], rows: list[list], widths: list[float], extra_commands=None):
    """A grid table with repeating header row and wrapped cells.

    ``extra_commands`` appends TableStyle commands after the base
    style (e.g. per-cell status tinting), so sibling document
    renderers can customise cells without duplicating this style.
    """
    data = [
        [Paragraph(_esc(h), _CELL_HEADER) for h in headers],
    ]
    for row in rows:
        data.append([Paragraph(_esc(c), _CELL) for c in row])
    table = Table(
        data,
        colWidths=[w * inch for w in widths],
        repeatRows=1,
    )
    commands = [
        ("BACKGROUND", (0, 0), (-1, 0), NAVY),
        ("GRID", (0, 0), (-1, -1), 0.4, GRID),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, ROW_TINT]),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
    ]
    if extra_commands:
        commands.extend(extra_commands)
    table.setStyle(TableStyle(commands))
    return table


def _empty(message: str) -> Paragraph:
    return Paragraph(_esc(message), _EMPTY)


def _kv_table(pairs: list[tuple[str, str]]):
    """Two-column key/value block for the student header."""
    label = ParagraphStyle(
        "er-kv-label",
        parent=_CELL,
        fontName="Helvetica-Bold",
        textColor=STEEL,
    )
    data = [[Paragraph(_esc(k), label), Paragraph(_esc(v), _CELL)] for k, v in pairs]
    table = Table(
        data,
        colWidths=[1.3 * inch, CONTENT_WIDTH - 1.3 * inch],
    )
    table.setStyle(
        TableStyle(
            [
                ("BOX", (0, 0), (-1, -1), 0.6, GRID),
                ("LINEBELOW", (0, 0), (-1, -2), 0.3, GRID),
                ("BACKGROUND", (0, 0), (0, -1), ROW_TINT),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("TOPPADDING", (0, 0), (-1, -1), 3.5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
                ("LEFTPADDING", (0, 0), (-1, -1), 5),
                ("RIGHTPADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    return table


# ── Sections ───────────────────────────────────────────
def _student_block(document: dict) -> list:
    student = document.get("student", {})
    name = (
        student.get("full_name")
        or " ".join(
            filter(
                None,
                [
                    student.get("first_name"),
                    student.get("last_name"),
                ],
            )
        )
        or student.get("email")
    )
    return [
        Paragraph("Student Information", _H2),
        _kv_table(
            [
                ("Name", name),
                ("Email", student.get("email")),
                ("Role", student.get("role")),
                ("Staff ID", student.get("staff_id")),
                ("User ID", student.get("id")),
            ]
        ),
    ]


def _summary_block(document: dict) -> list:
    gpa = document.get("gpa")
    credits = document.get("credits_earned", 0)
    return [
        Paragraph("Academic Summary", _H2),
        _kv_table(
            [
                ("Cumulative GPA", (f"{gpa} (4.0 scale)" if gpa else "Not yet graded")),
                ("Credits earned", credits),
                ("Courses with grades", len(document.get("transcript", []))),
            ]
        ),
    ]


def _transcript_block(document: dict) -> list:
    rows = document.get("transcript", [])
    if not rows:
        return [Paragraph("Transcript", _H2), _empty("No published grades on record.")]
    table = _table(
        ["Course", "Title", "Sec", "Term", "Cr", "Score", "Grade", "Instructor", "Completed"],
        [
            [
                r["course_code"],
                r["course_title"],
                r["section"],
                r["term"],
                r["credits"],
                r["total_score"],
                r["letter_grade"],
                r["instructor"],
                r["completion_date"],
            ]
            for r in rows
        ],
        [0.8, 1.45, 0.4, 0.85, 0.35, 0.55, 0.55, 1.1, 0.95],
    )
    return [
        Paragraph("Transcript", _H2),
        Paragraph("Latest published grade per course offering.", _NOTE),
        table,
    ]


def _grade_history_block(document: dict) -> list:
    rows = document.get("grade_records", [])
    if not rows:
        return [Paragraph("Grade History", _H2), _empty("No grade records on record.")]
    table = _table(
        [
            "Course",
            "Title",
            "Term",
            "Score",
            "Grade",
            "State",
            "Ver",
            "Published",
            "Correction reason",
        ],
        [
            [
                r["course_code"],
                r["course_title"],
                r["term"],
                r["total_score"],
                r["letter_grade"],
                r["state"],
                r["version"],
                _fmt_dt(r["published_at"]),
                r["correction_reason"],
            ]
            for r in rows
        ],
        [0.7, 1.3, 0.8, 0.55, 0.55, 0.75, 0.4, 0.85, 1.1],
    )
    return [
        Paragraph("Grade History (Audit Trail)", _H2),
        Paragraph(
            "Every grade-record version, including drafts and versions superseded by corrections.",
            _NOTE,
        ),
        table,
    ]


def _assessment_block(document: dict) -> list:
    rows = document.get("assessment_submissions", [])
    if not rows:
        return [
            Paragraph("Assessment Submissions", _H2),
            _empty("No submitted assessment attempts."),
        ]
    table = _table(
        [
            "Assessment",
            "Course",
            "Term",
            "Attempt",
            "Status",
            "Submitted",
            "Score",
            "%",
            "Result",
            "Time",
        ],
        [
            [
                r["assessment_title"],
                r["course_code"],
                r["term"],
                r["attempt_number"],
                r["status"],
                _fmt_dt(r["submitted_at"]),
                r["total_score"],
                r["percentage"],
                ("Pass" if r["passed"] else "Fail") if r["passed"] is not None else None,
                (
                    f"{int(r['time_spent_seconds'] or 0) // 60}m "
                    f"{int(r['time_spent_seconds'] or 0) % 60}s"
                ),
            ]
            for r in rows
        ],
        [1.35, 0.7, 0.8, 0.55, 0.65, 0.9, 0.5, 0.45, 0.55, 0.55],
    )
    return [
        Paragraph("Assessment Submissions", _H2),
        Paragraph("Submitted and timed-out attempts only.", _NOTE),
        table,
    ]


def _attendance_block(document: dict) -> list:
    attendance = document.get("attendance", {}) or {}
    summaries = attendance.get("summary", [])
    sessions = attendance.get("sessions", [])
    blocks = [Paragraph("Attendance", _H2)]
    if summaries:
        blocks.append(Paragraph("Per-course summary.", _NOTE))
        blocks.append(
            _table(
                [
                    "Course",
                    "Title",
                    "Term",
                    "Meetings",
                    "Present",
                    "Late",
                    "Absent",
                    "Excused",
                    "Attendance",
                ],
                [
                    [
                        s["course_code"],
                        s["course_title"],
                        s["term"],
                        s["meetings"],
                        s["present"],
                        s["late"],
                        s["absent"],
                        s["excused"],
                        f"{s['attendance_pct']}%" if s["attendance_pct"] is not None else None,
                    ]
                    for s in summaries
                ],
                [0.75, 1.55, 0.85, 0.7, 0.6, 0.5, 0.55, 0.6, 0.9],
            )
        )
    else:
        blocks.append(_empty("No attendance records on file."))
    if sessions:
        blocks.append(Spacer(1, 6))
        blocks.append(Paragraph("Session detail.", _NOTE))
        blocks.append(
            _table(
                ["Course", "Date", "Topic", "Status", "Recorded"],
                [
                    [
                        s["course_code"],
                        s["date"],
                        s["topic"],
                        s["status"],
                        _fmt_dt(s["recorded_at"]),
                    ]
                    for s in sessions
                ],
                [0.8, 0.95, 3.05, 0.8, 1.4],
            )
        )
    return blocks


def _receipts_block(document: dict) -> list:
    rows = document.get("receipts", [])
    if not rows:
        return [Paragraph("Submission Receipts", _H2), _empty("No submission receipts on file.")]
    table = _table(
        [
            "Receipt",
            "Assessment",
            "Course",
            "Attempt",
            "Submitted",
            "Progress",
            "Flagged",
            "Time spent",
        ],
        [
            [
                r["receipt_id"][:12],
                r["assessment_title"],
                r["course_code"],
                r["attempt_number"],
                _fmt_dt(r["submitted_at"]),
                (
                    f"{r['questions_answered']}/{r['total_questions']}"
                    if r["total_questions"] is not None
                    else None
                ),
                r["questions_flagged"],
                r["time_spent"],
            ]
            for r in rows
        ],
        [1.35, 1.4, 0.7, 0.55, 0.95, 0.7, 0.55, 0.8],
    )
    return [
        Paragraph("Submission Receipts", _H2),
        Paragraph("Proof of submission for each attempt.", _NOTE),
        table,
    ]


# ── Entry point ────────────────────────────────────────
def render_education_record_pdf(document: dict, canvasmaker=None) -> bytes:
    """Render an education-record document dict as PDF bytes.

    ``canvasmaker`` is passed through to the document builder (reportlab's
    standard two-pass ``NumberedCanvas`` by default); tests can supply a
    subclass to inspect the content stream.
    """
    student = document.get("student", {})
    generated = _fmt_dt(document.get("generated_at")) or ""

    story = [
        Paragraph("Education Record", _TITLE),
        Paragraph("Aviatolms LMS — Official Student Record", _SUBTITLE),
        Paragraph(f"Generated {generated}", _GENERATED),
        Spacer(1, 4),
        *_student_block(document),
        *_summary_block(document),
        *_transcript_block(document),
        *_grade_history_block(document),
        *_assessment_block(document),
        *_attendance_block(document),
        *_receipts_block(document),
        Spacer(1, 18),
        Paragraph(CONFIDENTIAL, _NOTE),
    ]

    buffer = io.BytesIO()
    doc = BaseDocTemplate(
        buffer,
        pagesize=PAGE_SIZE,
        leftMargin=MARGIN,
        rightMargin=MARGIN,
        topMargin=MARGIN,
        bottomMargin=0.85 * inch,
        title=f"Education Record — {student.get('full_name') or ''}".strip(),
        author="Aviatolms LMS",
        subject="Student education record (FERPA protected)",
    )
    frame = Frame(
        doc.leftMargin,
        doc.bottomMargin,
        doc.width,
        doc.height,
        id="main",
    )
    doc.addPageTemplates(
        [
            PageTemplate(id="page", frames=[frame]),
        ]
    )
    doc.build(story, canvasmaker=canvasmaker or NumberedCanvas)
    return buffer.getvalue()
