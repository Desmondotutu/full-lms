"""
Printable PDF rendering for attendance reports (reportlab).

Renders the ``aviatolms-attendance/1`` document assembled by
``academic.services.attendance_report_service.build_attendance_report``
— the §5.1 "Per-Course Attendance" matrix row (session dates,
attendance status, hours attended, absence reasons).

reportlab rather than weasyprint, matching education_record_pdf: it is
pure-Python and renders deterministically. Style constants, table
helpers and the two-pass NumberedCanvas are imported from that module
rather than duplicated — the platform's documents must look alike, and
one place to fix accessibility or layout bugs beats two.

Layout: title block, course/student identification, attendance policy
note, per-student summary, course roll-up, then the session detail
matrix (the §5.1 "absence reasons" evidence) — every page footed with
the FERPA confidentiality line and "Page X of Y".
"""

from __future__ import annotations

import io

from reportlab.lib import colors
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
    _fmt_dt,
    _kv_table,
    _table,
)

NAVY = colors.HexColor("#1F3A5F")
STEEL = colors.HexColor("#3D5A80")
MUTED = colors.HexColor("#5A6577")

_TITLE = ParagraphStyle(
    "att-title",
    fontName="Helvetica-Bold",
    fontSize=19,
    leading=23,
    textColor=NAVY,
    spaceAfter=2,
)
_SUBTITLE = ParagraphStyle(
    "att-subtitle",
    fontName="Helvetica",
    fontSize=10.5,
    leading=14,
    textColor=STEEL,
    spaceAfter=2,
)
_GENERATED = ParagraphStyle(
    "att-generated",
    fontName="Helvetica",
    fontSize=8.5,
    leading=11,
    textColor=MUTED,
    spaceAfter=10,
)
_H2 = ParagraphStyle(
    "att-h2",
    fontName="Helvetica-Bold",
    fontSize=12,
    leading=15,
    textColor=NAVY,
    spaceBefore=14,
    spaceAfter=5,
    keepWithNext=True,
)
_NOTE = ParagraphStyle(
    "att-note",
    fontName="Helvetica-Oblique",
    fontSize=8.5,
    leading=11,
    textColor=MUTED,
    spaceBefore=3,
    spaceAfter=6,
)

#: Status colours are decorative only — the status word is always in
#: the adjacent column, so colour never carries meaning by itself
#: (WCAG 1.4.1).
_STATUS_FILL = {
    "present": colors.HexColor("#E6F2E8"),
    "late": colors.HexColor("#FBF3DF"),
    "absent": colors.HexColor("#FAE4E4"),
    "excused": colors.HexColor("#E8EAF2"),
    "unmarked": colors.HexColor("#F2F2F2"),
}


def _pct(ratio, meetings) -> str:
    if not meetings or ratio is None:
        return "—"
    return f"{round(ratio * 100, 1)}%"


def _header_block(document: dict) -> list:
    header = document.get("header", {})
    if document.get("scope") == "offering":
        pairs = [
            ("Course", f"{header.get('course_code')} — {header.get('course_title')}"),
            ("Section", header.get("section")),
            ("Term", header.get("term")),
            ("Students on roster", document["report"]["students"]),
            ("Sessions recorded", document["report"]["sessions"]),
        ]
    else:
        courses = {r["course_code"] for r in document.get("students", [])}
        pairs = [
            ("Student", header.get("student_name")),
            ("Email", header.get("email")),
            ("User ID", header.get("student_id")),
            ("Courses", len(courses)),
        ]
    return [
        Paragraph(
            "Attendance Report — Per Course"
            if document.get("scope") == "offering"
            else "Attendance Report — Student Record",
            _H2,
        ),
        _kv_table(pairs),
    ]


def _summary_block(document: dict) -> list:
    rows = document.get("students", [])
    if not rows:
        return [
            Paragraph("Student Attendance", _H2),
            _empty("No attendance records for this course."),
        ]
    table = _table(
        [
            "Course",
            "Student",
            "Sec",
            "Mtg",
            "Present",
            "Late",
            "Absent",
            "Excused",
            "Rate",
            "Hours attended",
        ],
        [
            [
                r["course_code"],
                r["student_name"],
                r["section"],
                r["scheduled_meetings"],
                r["present"],
                r["late"],
                r["absent"],
                r["excused"],
                _pct(r["attendance_ratio"], r["total_meetings"]),
                f"{r['attended_hours']:.2f}",
            ]
            for r in rows
        ],
        [0.7, 1.3, 0.35, 0.35, 0.5, 0.4, 0.5, 0.55, 0.5, 0.85],
    )
    return [
        Paragraph("Student Attendance", _H2),
        _table_note(document),
        table,
    ]


def _table_note(document: dict) -> Paragraph:
    missing = document["report"]["meetings_without_duration"]
    base = (
        "Hours attended counts a 'late' session in full (the student was "
        "present). This is not the gradebook attendance ratio, which counts "
        "late as half a meeting."
    )
    if missing:
        base += (
            f" {missing} session(s) have no recorded duration, so they "
            "contribute 0 hours rather than an estimate."
        )
    return Paragraph(base, _NOTE)


def _rollup_block(document: dict) -> list:
    """Course totals — present only when a student spans courses."""
    block = document.get("offerings") or []
    if not block:
        return []
    table = _table(
        ["Course", "Title", "Term", "Sessions", "Scheduled hrs", "Total hrs attended"],
        [
            [
                o["course_code"],
                o["course_title"],
                o["term"],
                o["scheduled_meetings"],
                f"{o['scheduled_hours']:.2f}",
                f"{o['total_hours_attended']:.2f}",
            ]
            for o in block
        ],
        [0.8, 1.7, 0.9, 0.6, 0.9, 1.1],
    )
    return [Paragraph("Course Roll-up", _H2), table]


def _detail_block(document: dict) -> list:
    """Session-by-session matrix — §5.1's absence-reason evidence."""
    rows = []
    for student_row in document.get("students", []):
        for session in student_row["sessions"]:
            rows.append((student_row, session))
    if not rows:
        return [Paragraph("Session Detail", _H2), _empty("No sessions recorded.")]

    # Status cells are tinted (decorative reinforcement only — the
    # status word is always in the cell, so colour never carries
    # meaning alone, WCAG 1.4.1).
    # BACKGROUND takes (cmd, (col,row)-start, (col,row)-end, colour).
    tints = [
        ("BACKGROUND", (4, index), (4, index), _STATUS_FILL[session["status"]])
        for index, (_student, session) in enumerate(rows, start=1)
        if session["status"] in _STATUS_FILL
    ]
    table = _table(
        ["Date", "Course", "Student", "Topic", "Status", "Absence/excuse reason", "Hrs"],
        [
            [
                session["date"],
                student_row["course_code"],
                student_row["student_name"],
                session["topic"],
                session["status"],
                session["reason"],
                f"{session['hours']:.2f}",
            ]
            for student_row, session in rows
        ],
        [0.8, 0.6, 1.15, 1.35, 0.6, 1.5, 0.35],
        extra_commands=tints,
    )

    return [Paragraph("Session Detail", _H2), table]


def _doc_subject(document: dict) -> str:
    """Course code (offering scope) or student name (student scope)."""
    header = document.get("header", {}) or {}
    return (header.get("course_code") or header.get("student_name") or "").strip()


def render_attendance_pdf(document: dict, canvasmaker=None) -> bytes:
    """Render an attendance document dict as PDF bytes.

    Pure function over the document — no DB access, unit-testable
    with a fabricated dict. ``canvasmaker`` is passed through so
    tests can inspect the content stream.
    """
    generated = _fmt_dt(document.get("generated_at")) or ""
    story = [
        Paragraph("Attendance Report", _TITLE),
        Paragraph("AviatoLMS — Per-Course Attendance (FERPA record)", _SUBTITLE),
        Paragraph(f"Generated {generated}", _GENERATED),
        Spacer(1, 4),
        *_header_block(document),
        *_summary_block(document),
        *_rollup_block(document),
        *_detail_block(document),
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
        title=f"Attendance Report — {_doc_subject(document)}",
        author="AviatoLMS LMS",
        subject="Per-course attendance report (FERPA protected)",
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
