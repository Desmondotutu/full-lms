"""Unicode font registration for reportlab PDFs.

reportlab's built-in Helvetica covers only Latin-1. Register the bundled
Noto Sans fonts (static/fonts/) so names in other scripts render correctly.
"""
from __future__ import annotations

from pathlib import Path

from django.conf import settings

FONT_REGULAR = "AppSans"
FONT_BOLD = "AppSans-Bold"

_FONT_FILES = {
    FONT_REGULAR: "NotoSans-Regular.ttf",
    FONT_BOLD: "NotoSans-Bold.ttf",
}


def register_pdf_fonts() -> tuple[str, str]:
    """Register the bundled Unicode fonts once and return (regular, bold)."""
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    registered = set(pdfmetrics.getRegisteredFontNames())
    font_dir = Path(settings.BASE_DIR) / "static" / "fonts"
    for name, filename in _FONT_FILES.items():
        if name not in registered:
            pdfmetrics.registerFont(TTFont(name, str(font_dir / filename)))
    pdfmetrics.registerFontFamily(
        FONT_REGULAR,
        normal=FONT_REGULAR,
        bold=FONT_BOLD,
        italic=FONT_REGULAR,
        boldItalic=FONT_BOLD,
    )
    return FONT_REGULAR, FONT_BOLD
