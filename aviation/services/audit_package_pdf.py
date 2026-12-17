"""
PDF rendering for the aviation audit package (Phase 2, Sprint 12 — Part V).

Turns the document assembled by
`aviation.services.regulatory.audit_package` into the paginated, printable
package an inspector is handed: readiness summary, the authority's
requirement checklist with the rule reference for every line, and the full
traceability record (hours, endorsements, checks, certificates, currency,
competency, waivers).

reportlab, like the education-record renderer next door: pure Python and
reliable in this environment. The renderer is a pure function over the
document dict — no DB access — so it can be unit-tested with a fabricated
package.
"""

from __future__ import annotations

import html
import io

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import inch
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

NAVY = colors.HexColor("#1F3A5F")
STEEL = colors.HexColor("#3D5A80")
ROW_TINT = colors.HexColor("#EDF1F7")
GRID = colors.HexColor("#9AA7B8")
INK = colors.HexColor("#1A1A1A")
MUTED = colors.HexColor("#5A6577")
GREEN = colors.HexColor("#1B5E20")
RED = colors.HexColor("#B71C1C")

TITLE = ParagraphStyle(
    "ap-title",
    fontName="Helvetica-Bold",
    fontSize=19,
    leading=23,
    textColor=NAVY,
    spaceAfter=2,
)
SUBTITLE = ParagraphStyle(
    "ap-subtitle",
    fontName="Helvetica",
    fontSize=10.5,
    leading=14,
    textColor=STEEL,
    spaceAfter=2,
)
GENERATED = ParagraphStyle(
    "ap-generated",
    fontName="Helvetica",
    fontSize=8.5,
    leading=11,
    textColor=MUTED,
)
H2 = ParagraphStyle(
    "ap-h2",
    fontName="Helvetica-Bold",
    fontSize=12.5,
    leading=16,
    textColor=NAVY,
    spaceBefore=12,
    spaceAfter=4,
)
NOTE = ParagraphStyle(
    "ap-note",
    fontName="Helvetica",
    fontSize=8.5,
    leading=11,
    textColor=MUTED,
    spaceAfter=4,
)
CELL = ParagraphStyle(
    "ap-cell",
    fontName="Helvetica",
    fontSize=8,
    leading=10,
    textColor=INK,
)
CELL_HEADER = ParagraphStyle(
    "ap-cell-header",
    fontName="Helvetica-Bold",
    fontSize=7.5,
    leading=9,
    textColor=colors.white,
)
CELL_MONO = ParagraphStyle(
    "ap-cell-mono",
    fontName="Courier",
    fontSize=7.5,
    leading=10,
    textColor=INK,
)
EMPTY = ParagraphStyle(
    "ap-empty",
    fontName="Helvetica-Oblique",
    fontSize=8.5,
    leading=11,
    textColor=MUTED,
)
VERDICT_OK = ParagraphStyle(
    "ap-ok",
    fontName="Helvetica-Bold",
    fontSize=11,
    leading=14,
    textColor=GREEN,
)
VERDICT_GAP = ParagraphStyle(
    "ap-gap",
    fontName="Helvetica-Bold",
    fontSize=11,
    leading=14,
    textColor=RED,
)

CONFIDENTIAL = (
    "CONFIDENTIAL — Training records of a named individual. Contains personal "
    "data (licence numbers, medical references, flight hours). Released to a "
    "civil aviation authority under that authority's legal basis; do not "
    "redistribute."
)


def _esc(value) -> str:
    if value is None or value == "":
        return "—"
    return html.escape(str(value), quote=False)


def _fmt(iso: str | None) -> str:
    if not iso:
        return None
    return str(iso).replace("T", " ")[:16]


def _table(headers, rows, widths, styles=None) -> Table:
    data = [[Paragraph(_esc(h), CELL_HEADER) for h in headers]]
    for row in rows:
        data.append([Paragraph(_esc(c), CELL) for c in row])
    table = Table(data, colWidths=[w * inch for w in widths], repeatRows=1)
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
    if styles:
        commands.extend(styles)
    table.setStyle(TableStyle(commands))
    return table


def _empty(message: str) -> Paragraph:
    return Paragraph(_esc(message), EMPTY)


def _summary_block(document: dict) -> list:
    student = document.get("student", {})
    authority = document.get("authority", {})
    readiness = document.get("readiness", {})
    blocks = [
        Paragraph("Audit Package", TITLE),
        Paragraph(
            f"{authority.get('name', '')} — {authority.get('rules', '')}",
            SUBTITLE,
        ),
        Paragraph(f"Generated {_fmt(document.get('generated_at'))}", GENERATED),
        Spacer(1, 6),
        Paragraph(
            f"{student.get('name', 'Unknown')} — readiness "
            f"{readiness.get('met', 0)}/{readiness.get('total', 0)} requirements "
            f"({readiness.get('percent', 0)}%)",
            VERDICT_OK if readiness.get("complete") else VERDICT_GAP,
        ),
        Spacer(1, 8),
        _table(
            ["Field", "Value"],
            [
                ["Student", student.get("name")],
                ["Student ID", student.get("student_id")],
                ["Email", student.get("email")],
                [
                    "Syllabus",
                    f"{student['syllabus']['code']} — {student['syllabus']['title']}"
                    if student.get("syllabus")
                    else None,
                ],
                ["Total logged hours", student.get("hours_total")],
                [
                    "Dual / solo / simulator",
                    " / ".join(
                        str(student.get("hours_by_kind", {}).get(k, 0))
                        for k in ("dual", "solo", "simulator")
                    ),
                ],
                ["Endorsements", student.get("endorsements")],
                ["Training checks", student.get("training_checks")],
                ["Type certificates", student.get("type_certificates")],
                ["Competency assessments", student.get("competency_assessments")],
                ["Stage waivers", student.get("waivers")],
                ["Open findings", student.get("open_findings")],
            ],
            [1.7, 5.0],
        ),
    ]
    return blocks


def _requirements_block(document: dict) -> list:
    requirements = document.get("requirements", [])
    blocks = [
        Paragraph("Regulatory requirements", H2),
        Paragraph(
            "Every line an inspector of this authority checks, with the rule it "
            "comes from and whether the record satisfies it today.",
            NOTE,
        ),
    ]
    if not requirements:
        return blocks + [_empty("No requirements defined for this authority.")]
    styles = []
    for index, requirement in enumerate(requirements, start=1):
        if not requirement["met"]:
            styles.append(("TEXTCOLOR", (3, index), (3, index), RED))
    blocks.append(
        _table(
            ["Requirement", "Rule", "Met", "Evidence"],
            [
                [
                    r["label"],
                    r["reference"],
                    "yes" if r["met"] else "no",
                    "; ".join(f"{k}={v}" for k, v in _flatten(r.get("evidence")).items())[:120],
                ]
                for r in requirements
            ],
            [1.9, 1.25, 0.45, 3.1],
            styles,
        )
    )
    return blocks


def _flatten(evidence) -> dict:
    """Flatten nested evidence to ``a.b=value`` strings for the PDF cell."""
    out: dict[str, object] = {}

    def walk(prefix: str, value) -> None:
        if isinstance(value, dict):
            for key, nested in value.items():
                walk(f"{prefix}.{key}" if prefix else str(key), nested)
        elif isinstance(value, (list, tuple)):
            out[prefix] = ", ".join(str(v) for v in value) if value else ""
        else:
            out[prefix] = value

    walk("", evidence or {})
    return out


def _record_block(document: dict) -> list:
    record = document.get("record", {})
    blocks = [Paragraph("Traceability record", H2)]

    hours_by_kind = record.get("hours_by_kind", {})
    hours_by_aircraft = record.get("hours_by_aircraft", {})
    blocks.append(Paragraph("Flight hours by type and aircraft", NOTE))
    if hours_by_kind or hours_by_aircraft:
        kinds = list(hours_by_kind)
        blocks.append(
            _table(
                ["Kind", "Hours"] + [str(k) for k in hours_by_aircraft][:4],
                [
                    [k, hours_by_kind.get(k, 0)]
                    + [hours_by_aircraft.get(str(k), 0) for k in list(hours_by_aircraft)[:4]]
                    for k in kinds
                ],
                [1.1, 0.8, 1.1, 1.1, 1.1, 1.1],
            )
        )
    else:
        blocks.append(_empty("No flight hours on file."))

    blocks.append(Paragraph("Instructor endorsements", NOTE))
    endorsements = record.get("endorsements", [])
    blocks.append(
        _table(
            ["Type", "Instructor", "Signed", "Signature"],
            [
                [
                    e["type"],
                    e["instructor"],
                    _fmt(e.get("signed_at")),
                    (e.get("signature") or "")[:16],
                ]
                for e in endorsements
            ],
            [1.5, 2.0, 1.6, 1.6],
        )
        if endorsements
        else _empty("No endorsements on file.")
    )

    blocks.append(Paragraph("Training checks", NOTE))
    checks = record.get("training_checks", [])
    blocks.append(
        _table(
            ["Type", "Date", "Result", "Examiner"],
            [[c["type"], c["date"], c["result"], c["examiner"]] for c in checks],
            [1.7, 1.3, 1.1, 2.6],
        )
        if checks
        else _empty("No training checks on file.")
    )

    blocks.append(Paragraph("Certificates and currency", NOTE))
    rows = [
        [
            "Type certificate",
            f"{c['aircraft']} ({'revoked' if c['revoked'] else 'valid'})",
            c["expires"],
            c.get("reference", ""),
        ]
        for c in record.get("type_certificates", [])
    ]
    rows += [
        ["Licence", l["type"], l["expires"], f"{l['number']} · {l['state']}"]
        for l in record.get("licences", [])
    ]
    rows += [
        ["Medical", m["class"], m["expires"], f"{m['number']} · {m['state']}"]
        for m in record.get("medicals", [])
    ]
    rows += [
        ["Type rating", r["aircraft"], r["proficiency_due"], r["state"]]
        for r in record.get("type_ratings", [])
    ]
    blocks.append(
        _table(["Kind", "Detail", "Expires / due", "Reference"], rows, [1.5, 2.2, 1.4, 1.6])
        if rows
        else _empty("No certificates or licences on file.")
    )

    competency = record.get("competency", {})
    blocks.append(Paragraph("Competency", NOTE))
    blocks.append(
        _table(
            ["Assessments", "Levels recorded"],
            [
                [
                    competency.get("assessments", 0),
                    ", ".join(f"{k} ×{v}" for k, v in (competency.get("levels") or {}).items())
                    or "—",
                ]
            ],
            [1.4, 5.3],
        )
        if competency
        else _empty("No competency assessments on file.")
    )

    waivers = record.get("waivers", [])
    blocks.append(Paragraph("Stage waivers", NOTE))
    blocks.append(
        _table(
            ["Stage", "Reason", "Approved by"],
            [[w["stage"], w["reason"][:60], w["approved_by"]] for w in waivers],
            [1.2, 3.6, 1.9],
        )
        if waivers
        else _empty("No waivers — every prerequisite was met.")
    )
    return blocks


def render_audit_package_pdf(document: dict, canvasmaker=None) -> bytes:
    """Render an audit-package document dict as PDF bytes."""
    buffer = io.BytesIO()
    doc = BaseDocTemplate(
        buffer,
        pagesize=PAGE_SIZE,
        leftMargin=MARGIN,
        rightMargin=MARGIN,
        topMargin=MARGIN,
        bottomMargin=MARGIN,
        title=(
            f"Audit Package — {document.get('student', {}).get('name', '')}"
            f" — {document.get('authority', {}).get('name', '')}"
        ),
        author="AviatoLms",
        subject="Aviation training audit package",
    )
    frame = Frame(doc.leftMargin, doc.bottomMargin, doc.width, doc.height, id="main")
    doc.addPageTemplates([PageTemplate(id="page", frames=[frame])])
    story = [
        *_summary_block(document),
        *_requirements_block(document),
        *_record_block(document),
        Spacer(1, 18),
        Paragraph(CONFIDENTIAL, NOTE),
    ]
    if canvasmaker is not None:
        # reportlab treats an explicit canvasmaker=None as "call None".
        doc.build(story, canvasmaker=canvasmaker)
    else:
        doc.build(story)
    return buffer.getvalue()
