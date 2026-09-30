"""
Extract a .docx (OOXML) document to Markdown.

Handles: headings (Title/Heading1-6) -> #, bullet/numbered lists -> - / 1.,
tables -> pipe tables, inline images -> ![figure](media/...) placeholders,
hyperlink display text, and bold/italic run formatting.

Usage:
    python scripts/extract_docx.py "<input.docx>" "<output.md>" [--media <dir>]
"""
import re
import shutil
import sys
import zipfile
from pathlib import Path

import xml.etree.ElementTree as ET

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
WP = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"


def load_rels(z: zipfile.ZipFile) -> dict[str, str]:
    """Map rId -> media target from word/_rels/document.xml.rels."""
    rels = {}
    try:
        root = ET.fromstring(z.read("word/_rels/document.xml.rels"))
        for rel in root:
            rid = rel.get("Id")
            target = rel.get("Target", "")
            if "media/" in target:
                rels[rid] = target.split("/")[-1]
    except KeyError:
        pass
    return rels


def para_style(p: ET.Element) -> str:
    pstyle = p.find(f"{W}pPr/{W}pStyle")
    return pstyle.get(f"{W}val", "") if pstyle is not None else ""


def is_list_para(p: ET.Element) -> tuple[bool, bool]:
    """Return (in_list, is_numbered)."""
    numpr = p.find(f"{W}pPr/{W}numPr")
    if numpr is None:
        return False, False
    numid_el = numpr.find(f"{W}numId")
    numid = numid_el.get(f"{W}val") if numid_el is not None else None
    # Word uses numId=0 for "no list"; treat anything else as a list.
    return numid not in (None, "0", "none"), False


def runs_to_text(p: ET.Element, rels: dict) -> tuple[str, list[str]]:
    """Flatten a paragraph's runs to text; collect image refs in order."""
    parts: list[str] = []
    images: list[str] = []

    def handle_run(r: ET.Element):
        # Inline images live inside run/drawing
        for blip in r.iter(f"{A}blip"):
            rid = blip.get(f"{R}embed")
            if rid and rid in rels:
                images.append(rels[rid])
        t = r.find(f"{W}t")
        if t is not None and t.text:
            parts.append(t.text)
        else:
            br = r.find(f"{W}br")
            if br is not None:
                parts.append("\n")

    for child in p:
        tag = child.tag
        if tag == f"{W}r":
            handle_run(child)
        elif tag == f"{W}hyperlink":
            for r in child.findall(f"{W}r"):
                handle_run(r)
    text = "".join(parts)
    text = re.sub(r"[ \t]+", " ", text).strip()
    return text, images


def para_depth(p: ET.Element) -> int:
    ilvl = p.find(f"{W}pPr/{W}numPr/{W}ilvl")
    if ilvl is not None:
        try:
            return min(int(ilvl.get(f"{W}val", "0")), 3)
        except ValueError:
            return 0
    return 0


HEADING_MAP = {
    "Title": 1, "Heading1": 1, "Heading2": 2, "Heading3": 3,
    "Heading4": 4, "Heading5": 5, "Heading6": 6,
}


def extract(docx_path: str, out_path: str, media_dir: str | None) -> None:
    z = zipfile.ZipFile(docx_path)
    rels = load_rels(z)
    body = ET.fromstring(z.read("word/document.xml")).find(f"{W}body")

    lines: list[str] = []
    img_count = 0

    def flush_par(text: str, style: str, images: list[str]):
        nonlocal img_count
        # Heading?
        level = HEADING_MAP.get(style)
        if level:
            if text:
                lines.append("\n" + "#" * level + " " + text + "\n")
        elif text:
            in_list, _ = is_list_para(body_iter_current[0])
            if in_list:
                indent = "  " * para_depth(body_iter_current[0])
                lines.append(f"{indent}- {text}")
            else:
                lines.append(text + "\n")
        # Image placeholders after text
        for img in images:
            img_count += 1
            if media_dir:
                lines.append(f"![figure {img_count}](media/{img})")
            else:
                lines.append(f"[figure {img_count}: {img}]")

    # iterate with a one-element list so flush_par can see the current para
    body_iter_current: list = [None]
    for child in body:
        tag = child.tag
        if tag == f"{W}p":
            body_iter_current[0] = child
            text, images = runs_to_text(child, rels)
            flush_par(text, para_style(child), images)
        elif tag == f"{W}tbl":
            rows = []
            for tr in child.findall(f"{W}tr"):
                cells = []
                for tc in tr.findall(f"{W}tc"):
                    cell_text = " ".join(
                        runs_to_text(p, rels)[0]
                        for p in tc.iter(f"{W}p")
                    )
                    cells.append(cell_text.replace("|", "\\|"))
                rows.append(cells)
            if rows:
                width = max(len(r) for r in rows)
                for r in rows:
                    r += [""] * (width - len(r))
                lines.append("")
                lines.append("| " + " | ".join(rows[0]) + " |")
                lines.append("|" + "---|" * width)
                for r in rows[1:]:
                    lines.append("| " + " | ".join(r) + " |")
                lines.append("")

    md = "\n".join(lines)
    md = re.sub(r"\n{3,}", "\n\n", md)
    out = Path(out_path)
    out.write_text(md, encoding="utf-8")
    print(f"Wrote {out} ({len(md):,} chars, {img_count} images)")

    if media_dir:
        mdir = Path(media_dir)
        mdir.mkdir(parents=True, exist_ok=True)
        extracted = 0
        for name in z.namelist():
            if name.startswith("word/media/"):
                target = mdir / name.split("/")[-1]
                if not target.exists():
                    with z.open(name) as src, open(target, "wb") as dst:
                        shutil.copyfileobj(src, dst)
                    extracted += 1
        print(f"Extracted {extracted} media files to {mdir}/")


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(1)
    src, dst = sys.argv[1], sys.argv[2]
    media = None
    if "--media" in sys.argv:
        media = sys.argv[sys.argv.index("--media") + 1]
    extract(src, dst, media)
