#!/usr/bin/env python
"""Extract readable Markdown text from a .docx file (standard library only).

A .docx is a ZIP containing ``word/document.xml``. This walks the body in
document order and renders paragraphs, headings, lists and tables, so the
result can be read, searched and diffed like any other document.

Usage:
    python scripts/extract_docx.py docs/final/reference-documents/TOE.docx
    python scripts/extract_docx.py doc1.docx doc2.docx --out-dir /tmp/x
"""

from __future__ import annotations

import argparse
import re
import sys
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
DEFAULT_PART = "word/document.xml"

#: Body text lives in document.xml; address blocks, page footers and notes live
#: in separate parts that a naive reader misses. Order matters for readability.
_PART_KINDS = {"document": 0, "header": 1, "footer": 2, "footnotes": 3, "endnotes": 4}
_PART_RE = re.compile(r"word/([a-z]+?)(\d*)\.xml\Z")


def _part_key(name: str) -> tuple[int, int]:
    match = _PART_RE.match(name)
    if not match:
        return (99, 0)
    return (_PART_KINDS.get(match.group(1), 50), int(match.group(2) or 0))


def _parts_to_read(names: list[str]) -> list[str]:
    """The XML parts worth rendering, in reading order."""
    return sorted((n for n in names if _PART_RE.match(n)), key=_part_key)


def _text_of(element: ET.Element) -> str:
    """Concatenate the runs inside a paragraph/cell, keeping tabs and breaks."""
    parts: list[str] = []
    for node in element.iter():
        if node.tag == f"{W}t":
            parts.append(node.text or "")
        elif node.tag == f"{W}tab":
            parts.append("\t")
        elif node.tag in (f"{W}br", f"{W}cr"):
            parts.append("\n")
    return "".join(parts)


def _paragraph_style(paragraph: ET.Element) -> str:
    ppr = paragraph.find(f"{W}pPr")
    if ppr is None:
        return ""
    style = ppr.find(f"{W}pStyle")
    return (style.get(f"{W}val") or "") if style is not None else ""


def _is_list_item(paragraph: ET.Element) -> bool:
    ppr = paragraph.find(f"{W}pPr")
    return ppr is not None and ppr.find(f"{W}numPr") is not None


def _render_paragraph(paragraph: ET.Element) -> str:
    text = _text_of(paragraph).strip()
    if not text:
        return ""
    style = _paragraph_style(paragraph).lower()
    heading = re.match(r"heading(\d)", style)
    if heading:
        return f"{'#' * min(int(heading.group(1)), 6)} {text}"
    if style.startswith("title"):
        return f"# {text}"
    if _is_list_item(paragraph):
        return f"- {text}"
    return text


def _render_table(table: ET.Element) -> list[str]:
    lines: list[str] = []
    for row in table.findall(f"{W}tr"):
        cells = [_text_of(cell).strip().replace("\n", " ") for cell in row.findall(f"{W}tc")]
        if any(cells):
            lines.append("| " + " | ".join(cells) + " |")
    return lines


def _walk(parent: ET.Element, out: list[str], stats: dict[str, int]) -> None:
    """Render block-level children in document order.

    Content controls (``w:sdt``), ``w:customXml`` and legacy ``w:smartTag`` wrap
    real paragraphs and tables — cover pages and address blocks usually live
    inside one — so they must be descended into rather than skipped.
    """
    for child in parent:
        tag = child.tag
        if tag == f"{W}p":
            rendered = _render_paragraph(child)
            if rendered:
                out.append(rendered)
                stats["paragraphs"] += 1
                if rendered.startswith("#"):
                    stats["headings"] += 1
                elif rendered.startswith("- "):
                    stats["list_items"] += 1
        elif tag == f"{W}tbl":
            rows = _render_table(child)
            if rows:
                out.append("")
                out.extend(rows)
                out.append("")
                stats["tables"] += 1
        elif tag == f"{W}sdt":
            content = child.find(f"{W}sdtContent")
            if content is not None:
                _walk(content, out, stats)
        elif tag in (f"{W}customXml", f"{W}smartTag"):
            _walk(child, out, stats)
        elif tag in (
            f"{W}footnotes",
            f"{W}endnotes",
            f"{W}footnote",
            f"{W}endnote",
            f"{W}comment",
        ):
            # Notes and comments are containers, not block elements.
            _walk(child, out, stats)


def extract(path: Path) -> tuple[str, dict[str, int]]:
    """Return (markdown, stats) for a .docx file, body plus headers/footers/notes."""
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        parts = _parts_to_read(names)
        if DEFAULT_PART not in parts:
            raise SystemExit(f"{path}: no {DEFAULT_PART} inside the archive")
        bodies = {name: archive.read(name) for name in parts}

    out: list[str] = []
    stats: dict[str, int] = {
        "paragraphs": 0,
        "headings": 0,
        "tables": 0,
        "list_items": 0,
        "parts": len(parts),
    }

    for name in parts:
        root = ET.fromstring(bodies[name])
        # Headers/footers/notes have no w:body — their root is the container.
        container = root.find(f"{W}body")
        if container is None:
            container = root
        if name != DEFAULT_PART:
            out.extend(["", f"<!-- {name} -->", ""])
        _walk(container, out, stats)

    markdown = "\n".join(out).strip() + "\n"
    stats["words"] = len(markdown.split())
    stats["characters"] = len(markdown)
    return markdown, stats


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Extract .docx text to Markdown.")
    parser.add_argument("paths", nargs="+", type=Path, help="one or more .docx files")
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=None,
        help="where to write <name>.extracted.md (default: beside the source)",
    )
    parser.add_argument("--stdout", action="store_true", help="also print the text")
    args = parser.parse_args(argv)

    for source in args.paths:
        if not source.is_file():
            print(f"MISSING {source}", file=sys.stderr)
            return 1
        markdown, stats = extract(source)
        target_dir = args.out_dir or source.parent
        target_dir.mkdir(parents=True, exist_ok=True)
        target = target_dir / f"{source.stem}.extracted.md"
        target.write_text(markdown, encoding="utf-8")
        print(
            f"{source.name} -> {target}  "
            f"({stats['words']} words, {stats['paragraphs']} paragraphs, "
            f"{stats['headings']} headings, {stats['tables']} tables, "
            f"{stats['list_items']} list items)"
        )
        if args.stdout:
            print(markdown)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
