"""
Content accessibility checking service — WCAG 2.2 AA / Ally parity.

Implements the checks behind docs/compare/blackboard-gap-analysis.md
row #23 (Ally-style accessibility scoring) using the standard library
only — this environment has no bs4 / lxml / pypdf, so:

- HTML / rich text is parsed with ``html.parser.HTMLParser``.
- Office documents (docx/xlsx/pptx) are inspected via ``zipfile`` +
  ``xml.etree.ElementTree`` (they are ZIP containers of XML parts).
- PDFs are scanned raw: streams are zlib-inflated and searched for
  text-showing operators (Tj / TJ / Tf).

Checks performed:
  * missing alt text on images (WCAG 1.1.1)
  * heading hierarchy — skips, empty headings, missing top level (1.3.1)
  * low-contrast inline color patterns (1.4.3)
  * table header structures — headerless data tables, missing scope (1.3.1)
  * iframe titles (4.1.2), link text quality (2.4.4), media captions
  * duration warnings for long media / missing duration metadata
  * document-level checks: empty docs, unmarked table header rows,
    images without alt text, scanned/image-only PDFs

Scoring: 100 minus 15 per error, 5 per warning, 2 per info (floor 0).
Reports are immutable once saved; re-checking creates a new
``ContentAccessibilityReport`` row (see the model docstring).
"""

from __future__ import annotations

import io
import re
import zipfile
import zlib
from html.parser import HTMLParser
from xml.etree import ElementTree

# ---------------------------------------------------------------------------
# Issue helpers
# ---------------------------------------------------------------------------

SEVERITY_ORDER = {"error": 0, "warning": 1, "info": 2}


def _issue(severity, code, message, selector=None, line=None, fix=None):
    """Build one issue dict for ``ContentAccessibilityReport.issues``."""
    out = {"severity": severity, "code": code, "message": message}
    if selector:
        out["selector"] = selector
    if line is not None:
        out["line"] = line
    if fix:
        out["fix"] = fix
    return out


def _dedupe(issues):
    seen = set()
    out = []
    for i in issues:
        key = (i["code"], i["message"], i.get("selector"), i.get("line"))
        if key in seen:
            continue
        seen.add(key)
        out.append(i)
    return out


def _compute_score(issues):
    score = 100
    for i in issues:
        score -= {"error": 15, "warning": 5, "info": 2}.get(i["severity"], 2)
    return max(0, score)


# ---------------------------------------------------------------------------
# Color / contrast utilities (WCAG 2.x relative luminance)
# ---------------------------------------------------------------------------

_NAMED_COLORS = {
    "black": (0, 0, 0),
    "white": (255, 255, 255),
    "red": (255, 0, 0),
    "green": (0, 128, 0),
    "blue": (0, 0, 255),
    "yellow": (255, 255, 0),
    "gray": (128, 128, 128),
    "grey": (128, 128, 128),
    "silver": (192, 192, 192),
    "maroon": (128, 0, 0),
    "purple": (128, 0, 128),
    "fuchsia": (255, 0, 255),
    "lime": (0, 255, 0),
    "olive": (128, 128, 0),
    "navy": (0, 0, 128),
    "teal": (0, 128, 128),
    "aqua": (0, 255, 255),
    "cyan": (0, 255, 255),
    "magenta": (255, 0, 255),
    "orange": (255, 165, 0),
    "pink": (255, 192, 203),
    "brown": (165, 42, 42),
    "gold": (255, 215, 0),
    "beige": (245, 245, 220),
    "ivory": (255, 255, 240),
    "khaki": (240, 230, 140),
    "lightgray": (211, 211, 211),
    "lightgrey": (211, 211, 211),
    "darkgray": (169, 169, 169),
    "darkgrey": (169, 169, 169),
    "lightblue": (173, 216, 230),
    "lightgreen": (144, 238, 144),
    "lightyellow": (255, 255, 224),
    "darkblue": (0, 0, 139),
    "darkgreen": (0, 100, 0),
    "darkred": (139, 0, 0),
    "darkorange": (255, 140, 0),
    "darkslategray": (47, 79, 79),
    "whitesmoke": (245, 245, 245),
    "snow": (255, 250, 250),
}


def _parse_color(token):
    """Parse a CSS color token -> (r, g, b) or None if unparseable."""
    token = token.strip().lower()
    if token in _NAMED_COLORS:
        return _NAMED_COLORS[token]
    if token.startswith("#"):
        hexs = token[1:]
        if len(hexs) == 3:
            try:
                return tuple(int(c * 2, 16) for c in hexs)
            except ValueError:
                return None
        if len(hexs) == 6:
            try:
                return tuple(int(hexs[i : i + 2], 16) for i in (0, 2, 4))
            except ValueError:
                return None
    m = re.match(
        r"rgba?\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})",
        token,
    )
    if m:
        rgb = tuple(int(m.group(i)) for i in (1, 2, 3))
        if all(v <= 255 for v in rgb):
            return rgb
    return None


def _relative_luminance(rgb):
    def channel(value):
        c = value / 255.0
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (channel(v) for v in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast_ratio(rgb1, rgb2):
    l1 = _relative_luminance(rgb1)
    l2 = _relative_luminance(rgb2)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


# ---------------------------------------------------------------------------
# HTML / rich-text checks
# ---------------------------------------------------------------------------

_HEADING_TAGS = ("h1", "h2", "h3", "h4", "h5", "h6")
_VAGUE_LINK_TEXT = {
    "click here",
    "here",
    "read more",
    "more",
    "link",
    "this",
    "learn more",
    "click",
    "go",
    "continue",
}
_LONG_MEDIA_MINUTES = 20


class _HTMLAccessibilityParser(HTMLParser):
    """Collects accessibility signals from an HTML fragment."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.images = []  # (has_alt, line, src)
        self.headings = []  # (level, text, line)
        self.tables = []  # dicts finalized on </table>
        self.iframes = []  # (has_title, line, src)
        self.links = []  # (text, has_img, line, href)
        self.media = []  # (kind, has_captions, line)
        self.color_pairs = []  # (severity, ratio, tag, line)
        self._table_stack = []
        self._link_stack = []  # [text_parts, has_img, line, href]
        self._media_stack = []  # [kind, has_captions, line]
        self._heading = None  # [level, parts, line]

    # -- start tags ------------------------------------------------------

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        line = self.getpos()[0]

        if tag == "img":
            self.images.append(("alt" in a, line, a.get("src", "")))
            if self._link_stack:
                self._link_stack[-1][1] = True
        elif tag in _HEADING_TAGS:
            self._heading = [int(tag[1]), [], line]
        elif tag == "table":
            self._table_stack.append(
                {
                    "th": 0,
                    "td": 0,
                    "th_no_scope": 0,
                    "caption": False,
                    "labeled": bool(a.get("aria-label") or a.get("aria-labelledby")),
                    "line": line,
                }
            )
        elif tag == "th":
            if self._table_stack:
                t = self._table_stack[-1]
                t["th"] += 1
                if not a.get("scope"):
                    t["th_no_scope"] += 1
        elif tag == "td":
            if self._table_stack:
                self._table_stack[-1]["td"] += 1
        elif tag == "caption":
            if self._table_stack:
                self._table_stack[-1]["caption"] = True
        elif tag == "a" and a.get("href"):
            self._link_stack.append(["", False, line, a.get("href", "")])
        elif tag in ("video", "audio"):
            self._media_stack.append([tag, False, line])
        elif tag == "track":
            if self._media_stack and a.get("kind", "subtitles") in (
                "captions",
                "subtitles",
            ):
                self._media_stack[-1][1] = True
        elif tag == "iframe":
            self.iframes.append((bool(a.get("title")), line, a.get("src", "")))

        # Low-contrast inline color patterns (WCAG 1.4.3)
        fg = bg = None
        style = a.get("style", "")
        for decl in style.split(";"):
            if ":" not in decl:
                continue
            prop, val = decl.split(":", 1)
            prop = prop.strip().lower()
            if prop == "color":
                fg = _parse_color(val)
            elif prop in ("background-color", "background"):
                bg = _parse_color(val)
        if bg is None and a.get("bgcolor"):
            bg = _parse_color(a["bgcolor"])
        if fg is not None and bg is not None:
            ratio = _contrast_ratio(fg, bg)
            if ratio < 4.5:
                sev = "error" if ratio < 3.0 else "warning"
                self.color_pairs.append((sev, ratio, tag, line))

    def handle_startendtag(self, tag, attrs):
        # XHTML-style self-closing tags (<img ... />)
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    # -- text ------------------------------------------------------------

    def handle_data(self, data):
        if self._heading is not None:
            self._heading[1].append(data)
        for link in self._link_stack:
            link[0] += data

    # -- end tags --------------------------------------------------------

    def handle_endtag(self, tag):
        if tag in _HEADING_TAGS and self._heading is not None:
            level, parts, line = self._heading
            self.headings.append((level, "".join(parts), line))
            self._heading = None
        elif tag == "table" and self._table_stack:
            self.tables.append(self._table_stack.pop())
        elif tag == "a" and self._link_stack:
            text, has_img, line, href = self._link_stack.pop()
            self.links.append((text.strip(), has_img, line, href))
        elif tag in ("video", "audio") and self._media_stack:
            kind, has_caps, line = self._media_stack.pop()
            self.media.append((kind, has_caps, line))


def _heading_issues(headings):
    """Shared heading-hierarchy checks (HTML and docx headings)."""
    issues = []
    if not headings:
        return issues
    if all(level > 1 for level, _, _ in headings):
        issues.append(
            _issue(
                "info",
                "missing-h1",
                "Content does not start with a top-level heading (h1).",
                fix="Add an h1 that names the page or topic, then nest sub-headings beneath it.",
            )
        )
    prev = None
    for level, text, line in headings:
        if not text.strip():
            issues.append(
                _issue(
                    "warning",
                    "empty-heading",
                    "Empty heading found — screen readers announce it as "
                    "navigation with no destination.",
                    selector=f"h{level}",
                    line=line,
                    fix="Add text to the heading or remove it.",
                )
            )
        if prev is not None and level > prev + 1:
            issues.append(
                _issue(
                    "warning",
                    "heading-level-skipped",
                    f"Heading level skipped (h{prev} → h{level}); the outline "
                    "jumps and is harder to navigate.",
                    selector=f"h{level}",
                    line=line,
                    fix=f"Use h{prev + 1} here, or insert an intermediate "
                    f"h{prev + 1} section first.",
                )
            )
        prev = level
    return issues


def check_html(body, duration_minutes=None, content_type=None):
    """Run all HTML / rich-text checks; return a list of issue dicts."""
    issues = []
    body = body or ""
    if not body.strip():
        issues.append(
            _issue(
                "info",
                "empty-body",
                "This content item has no rich-text body to check.",
                fix="Add content, or attach a document or video instead.",
            )
        )
        return issues

    parser = _HTMLAccessibilityParser()
    try:
        parser.feed(body)
        parser.close()
    except Exception:
        # Malformed HTML should never crash the check — HTMLParser is
        # lenient, but guard anyway and report what was collected.
        issues.append(
            _issue(
                "info",
                "parse-degraded",
                "The HTML could not be fully parsed; results may be partial.",
            )
        )

    # Alt text (WCAG 1.1.1)
    for has_alt, line, _src in parser.images:
        if not has_alt:
            issues.append(
                _issue(
                    "error",
                    "missing-alt-text",
                    "Image is missing alternative text; screen readers cannot convey its purpose.",
                    selector="img",
                    line=line,
                    fix="Add a concise alt attribute describing the image, or "
                    'alt="" if it is purely decorative.',
                )
            )

    # Heading hierarchy (WCAG 1.3.1)
    issues.extend(_heading_issues(parser.headings))

    # Table header structures (WCAG 1.3.1)
    for t in parser.tables:
        if t["td"] > 0 and t["th"] == 0:
            issues.append(
                _issue(
                    "error",
                    "table-missing-headers",
                    "Data table has no header cells (<th>); screen readers "
                    "cannot announce row/column context.",
                    selector="table",
                    line=t["line"],
                    fix='Mark the header row/column cells with <th scope="col"> '
                    'or <th scope="row">.',
                )
            )
        elif t["th"] > 0 and t["th_no_scope"] == t["th"]:
            issues.append(
                _issue(
                    "warning",
                    "table-th-missing-scope",
                    "Table header cells lack a scope attribute.",
                    selector="th",
                    line=t["line"],
                    fix='Add scope="col" or scope="row" to every <th>.',
                )
            )
        if not t["caption"] and not t["labeled"] and (t["th"] or t["td"]):
            issues.append(
                _issue(
                    "info",
                    "table-missing-caption",
                    "Table has no caption or aria-label; its purpose is not "
                    "programmatically associated.",
                    selector="table",
                    line=t["line"],
                    fix="Add a <caption> or aria-label describing the table.",
                )
            )

    # Iframe titles (WCAG 4.1.2)
    for has_title, line, _src in parser.iframes:
        if not has_title:
            issues.append(
                _issue(
                    "error",
                    "iframe-missing-title",
                    "Embedded frame has no title; assistive tech cannot identify its content.",
                    selector="iframe",
                    line=line,
                    fix="Add a title attribute naming the embedded content.",
                )
            )

    # Link text quality (WCAG 2.4.4)
    for text, has_img, line, _href in parser.links:
        if not text and not has_img:
            issues.append(
                _issue(
                    "error",
                    "empty-link-text",
                    "Link has no accessible text.",
                    selector="a",
                    line=line,
                    fix="Add descriptive text inside the <a> element.",
                )
            )
        elif text.lower() in _VAGUE_LINK_TEXT:
            issues.append(
                _issue(
                    "warning",
                    "vague-link-text",
                    f'Link text "{text}" does not describe its destination.',
                    selector="a",
                    line=line,
                    fix="Rewrite the link text to name the target, e.g. "
                    '"Download the syllabus (PDF)".',
                )
            )

    # Media captions + duration warnings
    has_media = bool(parser.media)
    for kind, has_caps, line in parser.media:
        if not has_caps:
            issues.append(
                _issue(
                    "warning",
                    "media-missing-captions",
                    f"{kind.title()} has no captions/subtitles track.",
                    selector=kind,
                    line=line,
                    fix='Add a <track kind="captions"> element or provide a '
                    "caption file alongside the media.",
                )
            )
    if has_media or content_type in ("video_embed", "video_link"):
        if duration_minutes is None:
            issues.append(
                _issue(
                    "info",
                    "duration-missing",
                    "Estimated duration is not set for this media content.",
                    fix="Set the item's estimated duration so learners can plan their time.",
                )
            )
        elif duration_minutes > _LONG_MEDIA_MINUTES:
            issues.append(
                _issue(
                    "warning",
                    "duration-too-long",
                    f"Media is long ({duration_minutes} min) without an "
                    "indication of captions or chaptering.",
                    fix="Add captions and consider splitting into shorter, chaptered segments.",
                )
            )

    # Low-contrast inline patterns (WCAG 1.4.3)
    for sev, ratio, tag, line in parser.color_pairs:
        issues.append(
            _issue(
                sev,
                "low-contrast",
                f"Inline color combination on <{tag}> has a contrast ratio of "
                f"{ratio:.2f}:1 (minimum 4.5:1 for normal text, 3:1 for "
                "large text).",
                selector=tag,
                line=line,
                fix="Darken the text color or lighten the background until the "
                "ratio reaches at least 4.5:1.",
            )
        )

    return issues


# ---------------------------------------------------------------------------
# Document checks (docx / xlsx / pptx / pdf / txt)
# ---------------------------------------------------------------------------

_MAX_DOCUMENT_BYTES = 25 * 1024 * 1024  # skip huge files

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_WP = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"


def _document_issue(*args, **kwargs):
    return _issue(*args, **kwargs)


def _check_docx(data):
    issues = []
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            names = set(zf.namelist())
            if "word/document.xml" not in names:
                return [
                    _issue(
                        "error",
                        "docx-invalid",
                        "The .docx package is missing word/document.xml.",
                        fix="Re-export the document from Word.",
                    )
                ]
            root = ElementTree.fromstring(zf.read("word/document.xml"))

            # Text presence
            full_text = "".join((t.text or "") for t in root.iter(_W + "t")).strip()
            if not full_text:
                issues.append(
                    _issue(
                        "warning",
                        "document-empty-text",
                        "Document contains no extractable text.",
                        fix="Add text content, or run OCR if this is a scan.",
                    )
                )

            # Heading structure
            headings = []
            for idx, p in enumerate(root.iter(_W + "p"), start=1):
                pPr = p.find(_W + "pPr")
                style = None
                if pPr is not None:
                    pStyle = pPr.find(_W + "pStyle")
                    if pStyle is not None:
                        style = pStyle.get(_W + "val", "")
                level = None
                if style and re.search(r"heading", style, re.I):
                    m = re.search(r"(\d+)", style)
                    if m:
                        level = int(m.group(1))
                if level is None and pPr is not None:
                    outline = pPr.find(_W + "outlineLvl")
                    if outline is not None:
                        level = int(outline.get(_W + "val", "0")) + 1
                if level:
                    text = "".join((t.text or "") for t in p.iter(_W + "t"))
                    headings.append((level, text, idx))
            issues.extend(_heading_issues(headings))

            # Images without alt text (docPr descr/title)
            for doc_pr in root.iter(_WP + "docPr"):
                descr = (doc_pr.get("descr") or "").strip()
                title = (doc_pr.get("title") or "").strip()
                if not descr and not title:
                    issues.append(
                        _issue(
                            "error",
                            "missing-alt-text",
                            "Embedded image has no alt text (missing "
                            "description in the drawing properties).",
                            fix="Right-click the image → Edit Alt Text and add "
                            "a description (or mark it decorative).",
                        )
                    )

            # Tables without a marked header row
            for tbl in root.iter(_W + "tbl"):
                first_row = tbl.find(_W + "tr")
                marked = False
                if first_row is not None:
                    trPr = first_row.find(_W + "trPr")
                    if trPr is not None and trPr.find(_W + "tblHeader") is not None:
                        marked = True
                if not marked:
                    issues.append(
                        _issue(
                            "warning",
                            "table-missing-headers",
                            "Table has no header row marked as repeating headers.",
                            fix="Select the first row → Table Properties → Row → "
                            '"Repeat as header row at the top of each page".',
                        )
                    )
    except (zipfile.BadZipFile, ElementTree.ParseError):
        issues.append(
            _issue(
                "error",
                "docx-invalid",
                "The file is not a valid .docx (ZIP/XML) package.",
                fix="Re-export the document from Word.",
            )
        )
    return issues


def _check_xlsx(data):
    issues = []
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            names = zf.namelist()
            sheets = [n for n in names if re.match(r"xl/worksheets/sheet\d+\.xml$", n)]
            if not sheets:
                issues.append(
                    _issue(
                        "error",
                        "xlsx-invalid",
                        "Workbook contains no worksheets.",
                        fix="Open the file in Excel and verify it saved correctly.",
                    )
                )
                return issues

            text_parts = []
            if "xl/sharedStrings.xml" in names:
                try:
                    ss = ElementTree.fromstring(zf.read("xl/sharedStrings.xml"))
                    text_parts = [(t.text or "") for t in ss.iter(_S + "t")]
                except ElementTree.ParseError:
                    pass
            has_text = any(s.strip() for s in text_parts)
            if not has_text:
                issues.append(
                    _issue(
                        "warning",
                        "document-empty-text",
                        "Workbook contains no extractable text in its shared strings.",
                        fix="Add labels and headers so cells are not bare numbers.",
                    )
                )

            media = [n for n in names if n.startswith("xl/media/")]
            if media:
                issues.append(
                    _issue(
                        "info",
                        "images-unverified",
                        f"Workbook embeds {len(media)} image(s); alt text cannot "
                        "be verified automatically for spreadsheet drawings.",
                        fix="Add alt text to each image (Format Picture → Alt Text).",
                    )
                )
    except (zipfile.BadZipFile, ElementTree.ParseError):
        issues.append(
            _issue(
                "error",
                "xlsx-invalid",
                "The file is not a valid .xlsx (ZIP/XML) package.",
                fix="Re-save the workbook from Excel.",
            )
        )
    return issues


def _check_pptx(data):
    issues = []
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            names = zf.namelist()
            slides = sorted(
                (n for n in names if re.match(r"ppt/slides/slide\d+\.xml$", n)),
                key=lambda n: int(re.search(r"(\d+)", n).group(1)),
            )
            if not slides:
                issues.append(
                    _issue(
                        "error",
                        "pptx-invalid",
                        "Presentation contains no slides.",
                        fix="Open the file in PowerPoint and verify it saved correctly.",
                    )
                )
                return issues

            for slide_name in slides:
                root = ElementTree.fromstring(zf.read(slide_name))
                slide_no = int(re.search(r"(\d+)", slide_name).group(1))
                # Title placeholder present with text?
                titled = False
                for sp in root.iter(_P + "sp"):
                    ph = sp.find(f"{_P}nvSpPr/{_P}ph")
                    if ph is not None and ph.get("type", "title") == "title":
                        text = "".join((t.text or "") for t in sp.iter(_A + "t")).strip()
                        if text:
                            titled = True
                if not titled:
                    issues.append(
                        _issue(
                            "warning",
                            "missing-slide-title",
                            f"Slide {slide_no} has no title placeholder text; "
                            "screen reader users navigate by slide titles.",
                            line=slide_no,
                            fix="Add a title in the slide's title placeholder.",
                        )
                    )
                # Images without alt text
                for cnv in root.iter(_A + "cNvPr"):
                    descr = (cnv.get("descr") or "").strip()
                    title = (cnv.get("title") or "").strip()
                    if (
                        not descr
                        and not title
                        and cnv.get("name", "").lower().startswith("picture")
                    ):
                        issues.append(
                            _issue(
                                "error",
                                "missing-alt-text",
                                f"Slide {slide_no} contains an image without alt text.",
                                line=slide_no,
                                fix="Right-click the image → Edit Alt Text and add a description.",
                            )
                        )
    except (zipfile.BadZipFile, ElementTree.ParseError):
        issues.append(
            _issue(
                "error",
                "pptx-invalid",
                "The file is not a valid .pptx (ZIP/XML) package.",
                fix="Re-save the presentation from PowerPoint.",
            )
        )
    return issues


def _check_pdf(data):
    issues = []
    if not data.startswith(b"%PDF"):
        issues.append(
            _issue(
                "error",
                "pdf-invalid",
                "File does not appear to be a PDF.",
                fix="Upload a PDF file.",
            )
        )
        return issues

    page_count = len(re.findall(rb"/Type\s*/Page[^s]", data))
    if page_count == 0:
        issues.append(
            _issue(
                "error",
                "pdf-invalid",
                "PDF contains no pages.",
                fix="Re-export the document.",
            )
        )

    # Raw text extraction: inflate streams and look for text-showing ops
    text_found = False
    for m in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", data, re.S):
        chunk = m.group(1)
        try:
            decoded = zlib.decompress(chunk)
        except zlib.error:
            decoded = chunk
        if b"Tj" in decoded or b"TJ" in decoded or b"Tf" in decoded:
            text_found = True
            break
    if not text_found:
        issues.append(
            _issue(
                "warning",
                "pdf-no-extractable-text",
                "No extractable text found — this appears to be a scanned or "
                "image-only PDF; screen readers cannot read it.",
                fix="Run OCR (e.g. Adobe Acrobat's Recognize Text) and re-upload "
                "the searchable version.",
            )
        )

    if b"/Title" not in data:
        issues.append(
            _issue(
                "info",
                "pdf-missing-title-metadata",
                "PDF lacks a /Title document property.",
                fix="Set the document title in File → Properties so assistive "
                "tech announces it correctly.",
            )
        )
    return issues


def _check_plain_text(data):
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        try:
            text = data.decode("latin-1")
        except UnicodeDecodeError:
            return [
                _issue(
                    "info",
                    "text-encoding",
                    "Plain-text file uses an unrecognized encoding.",
                    fix="Re-save the file as UTF-8.",
                )
            ]
    if not text.strip():
        return [
            _issue(
                "warning",
                "document-empty-text",
                "File contains no text.",
                fix="Add content to the file.",
            )
        ]
    return []


def check_document(document_field):
    """
    Inspect an uploaded ``ContentItem.document`` file.

    Returns a list of issue dicts. Never raises — storage/parse failures
    become error issues so the API can still persist a report.
    """
    name = getattr(document_field, "name", "") or ""
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    try:
        storage = document_field.storage
        with storage.open(name, "rb") as fh:
            data = fh.read()
    except Exception:
        return [
            _issue(
                "error",
                "document-unreadable",
                "The uploaded document could not be read from storage.",
                fix="Re-upload the file.",
            )
        ]

    if not data:
        return [
            _issue(
                "error",
                "document-empty",
                "The uploaded document is empty.",
                fix="Upload a non-empty file.",
            )
        ]
    if len(data) > _MAX_DOCUMENT_BYTES:
        return [
            _issue(
                "info",
                "document-too-large",
                "File is larger than 25 MB; deep scanning was skipped.",
                fix="Review the document manually, or split it into smaller files.",
            )
        ]

    handlers = {
        "docx": _check_docx,
        "xlsx": _check_xlsx,
        "pptx": _check_pptx,
        "pdf": _check_pdf,
        "txt": _check_plain_text,
        "md": _check_plain_text,
    }
    handler = handlers.get(ext)
    if handler is None:
        return [
            _issue(
                "info",
                "unsupported-format",
                f'".{ext or "unknown"}" files cannot be automatically checked for accessibility.',
                fix="Review the document manually against WCAG 2.2 AA, or export "
                "it as PDF/DOCX for an automatic check.",
            )
        ]
    return handler(data)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def check_content_item(item, check_type=None):
    """
    Run an accessibility check over a ContentItem.

    Returns ``{check_type, score, issues, suggestions}``. ``check_type``
    defaults to auto-detection from the item's content type.
    """
    if check_type is None:
        check_type = "document" if item.content_type == "document" else "html"

    if check_type == "document":
        if not item.document:
            issues = [
                _issue(
                    "error",
                    "document-missing",
                    "Document check requested but the item has no uploaded file.",
                    fix="Upload a document, or run an HTML check instead.",
                )
            ]
        else:
            issues = check_document(item.document)
    else:
        issues = check_html(
            body=item.body,
            duration_minutes=item.duration_minutes,
            content_type=item.content_type,
        )

    issues = _dedupe(issues)
    suggestions = [dict(i) for i in issues if i.get("fix")]
    return {
        "check_type": check_type,
        "score": _compute_score(issues),
        "issues": issues,
        "suggestions": suggestions,
    }


# ---------------------------------------------------------------------------
# Ally-style alternative formats
# ---------------------------------------------------------------------------


def alternative_formats(item):
    """
    Inventory of Ally-style alternative formats for a content item.

    Each entry: {format, label, available, reason?}. Generation of the
    actual files (transcription, tagged PDF, braille) requires processing
    services; this endpoint reports availability honestly so the UI can
    show what is ready now versus what needs processing.
    """
    formats = []

    def add(fmt, label, available, reason=None):
        entry = {"format": fmt, "label": label, "available": available}
        if reason:
            entry["reason"] = reason
        formats.append(entry)

    ct = item.content_type

    if ct in ("video_embed", "video_link"):
        add("transcript", "Text transcript", False, "Requires an automatic transcription service.")
        add(
            "audio_description",
            "Audio description",
            False,
            "Requires an audio-description pipeline.",
        )
        if item.duration_minutes and item.duration_minutes > _LONG_MEDIA_MINUTES:
            add(
                "chapter_markers",
                "Chapter markers",
                False,
                "Long media — recommend splitting into chaptered segments.",
            )
        return formats

    if ct == "rich_text":
        add("semantic_html", "Semantic HTML", True)
        add("plain_text", "Plain text", True)
        add("epub", "ePub", False, "Requires an ePub generation service.")
        add("tagged_pdf", "Tagged PDF", False, "Requires a tagged-PDF generation service.")
        add(
            "electronic_braille",
            "Electronic Braille",
            False,
            "Requires a braille translation service.",
        )
        add("audio", "Audio (MP3)", False, "Requires a text-to-speech service.")
        add(
            "translated_version",
            "Translated version",
            False,
            "Requires a machine-translation service.",
        )
        return formats

    if ct == "document":
        add("original_download", "Original file", bool(item.document))
        ext = (
            item.document.name.rsplit(".", 1)[-1].lower()
            if item.document and "." in item.document.name
            else ""
        )
        if ext in ("pdf", "docx", "xlsx", "pptx", "txt", "md"):
            add("plain_text", "Plain text", True)
        else:
            add("plain_text", "Plain text", False, "No plain-text extractor for this file type.")
        if ext == "pdf":
            add(
                "ocr_pdf",
                "OCR'd PDF",
                False,
                "Only needed for scanned PDFs; requires an OCR service.",
            )
        add("tagged_pdf", "Tagged PDF", False, "Requires a tagged-PDF generation service.")
        add("audio", "Audio (MP3)", False, "Requires a text-to-speech service.")
        return formats

    if ct == "link":
        add("original_link", "Original link", True)
        return formats

    # activity placeholders and anything else
    add(
        "none",
        "No alternative formats",
        True,
        "This content type does not have alternative formats yet.",
    )
    return formats
