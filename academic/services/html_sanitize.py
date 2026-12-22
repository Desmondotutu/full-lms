"""Server-side HTML sanitisation for rich-text / document blocks (C1/C2).

No bleach/nh3 in the dependency set, so this is a stdlib ``html.parser``
allowlist sanitizer: known-safe tags/attributes survive, everything else
(script/style/iframe, event handlers, ``javascript:`` URLs, …) is dropped.
The frontend additionally runs DOMPurify on render — defence in depth, so a
payload that slips one layer still cannot execute.
"""
from html import escape
from html.parser import HTMLParser
from urllib.parse import urlparse

ALLOWED_TAGS = {
    "p", "br", "strong", "b", "em", "i", "u", "s", "a", "ul", "ol", "li",
    "h1", "h2", "h3", "h4", "blockquote", "code", "pre", "img", "table",
    "thead", "tbody", "tr", "th", "td", "span", "div", "hr",
}
VOID_TAGS = {"br", "img", "hr"}
# Tags whose *contents* are dropped too, not just the tag itself.
DROP_CONTENT_TAGS = {"script", "style", "iframe", "object", "embed", "form",
                     "noscript", "template", "svg", "math"}
ALLOWED_ATTRS = {
    "a": {"href", "title"},
    "img": {"src", "alt", "title", "width", "height"},
    "td": {"colspan", "rowspan"},
    "th": {"colspan", "rowspan"},
}
_SAFE_SCHEMES = {"http", "https", "mailto", ""}


def _safe_url(value: str) -> bool:
    value = (value or "").strip()
    if value.startswith(("/", "#")):
        return True
    return urlparse(value).scheme.lower() in _SAFE_SCHEMES


class _Sanitizer(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self._drop_depth = 0

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in DROP_CONTENT_TAGS:
            self._drop_depth += 1
            return
        if self._drop_depth or tag not in ALLOWED_TAGS:
            return
        allowed = ALLOWED_ATTRS.get(tag, set())
        parts = []
        for name, value in attrs:
            name = name.lower()
            if name not in allowed or value is None:
                continue
            if name in ("href", "src") and not _safe_url(value):
                continue
            parts.append(f' {name}="{escape(value, quote=True)}"')
        if tag == "a":
            parts.append(' rel="noopener noreferrer"')
        self.out.append(f"<{tag}{''.join(parts)}>")

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag.lower() in ALLOWED_TAGS and tag.lower() not in VOID_TAGS \
                and not self._drop_depth:
            self.out.append(f"</{tag.lower()}>")

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in DROP_CONTENT_TAGS:
            if self._drop_depth:
                self._drop_depth -= 1
            return
        if self._drop_depth or tag not in ALLOWED_TAGS or tag in VOID_TAGS:
            return
        self.out.append(f"</{tag}>")

    def handle_data(self, data):
        if not self._drop_depth:
            self.out.append(escape(data))


def sanitize_html(value) -> str:
    """Return ``value`` with only allowlisted markup surviving."""
    if not value:
        return ""
    parser = _Sanitizer()
    parser.feed(str(value))
    parser.close()
    return "".join(parser.out)


def sanitize_block_content(block_type: str, content: dict) -> dict:
    """Sanitise the HTML-bearing fields of a ContentBlock payload in place-copy."""
    if not isinstance(content, dict):
        return {}
    cleaned = dict(content)
    if block_type in ("text", "html"):
        cleaned["html"] = sanitize_html(cleaned.get("html", ""))
    if block_type == "knowledge-check":
        questions = []
        for q in cleaned.get("questions") or []:
            if not isinstance(q, dict):
                continue
            q = dict(q)
            q["prompt"] = sanitize_html(q.get("prompt", ""))
            if q.get("explanation"):
                q["explanation"] = sanitize_html(q["explanation"])
            questions.append(q)
        cleaned["questions"] = questions
    for key in ("url", "file_url", "image_url"):
        if cleaned.get(key) and not _safe_url(str(cleaned[key])):
            cleaned[key] = ""
    return cleaned
