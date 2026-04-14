"""Font detection and substitution for missing/corrupt fonts."""
from __future__ import annotations

import logging
from dataclasses import dataclass

import pikepdf

log = logging.getLogger("pdfeditor.pipeline")

FONT_SUBSTITUTION = {
    # Exact name matches for common PDF fonts
    "Arial": "NotoSans",
    "ArialMT": "NotoSans",
    "Arial-BoldMT": "NotoSans-Bold",
    "Arial-ItalicMT": "NotoSans-Italic",
    "Arial-BoldItalicMT": "NotoSans-BoldItalic",
    "Helvetica": "NotoSans",
    "Helvetica-Bold": "NotoSans-Bold",
    "Helvetica-Oblique": "NotoSans-Italic",
    "Helvetica-BoldOblique": "NotoSans-BoldItalic",
    "TimesNewRoman": "NotoSerif",
    "TimesNewRomanPSMT": "NotoSerif",
    "Times-Roman": "NotoSerif",
    "Times-Bold": "NotoSerif-Bold",
    "Times-Italic": "NotoSerif-Italic",
    "Times-BoldItalic": "NotoSerif-BoldItalic",
    "Courier": "NotoSansMono",
    "CourierNewPSMT": "NotoSansMono",
    "Courier-Bold": "NotoSansMono-Bold",
    # Generic family fallback
    "serif": "NotoSerif",
    "sans-serif": "NotoSans",
    "monospace": "NotoSansMono",
    # Script-based fallback
    "Adobe-GB1": "NotoSansCJKsc",
    "Adobe-CNS1": "NotoSansCJKtc",
    "Adobe-Japan1": "NotoSansCJKjp",
    "Adobe-Korea1": "NotoSansCJKkr",
    "Arabic": "NotoSansArabic",
    "Devanagari": "NotoSansDevanagari",
    "Hebrew": "NotoSansHebrew",
    "Thai": "NotoSansThai",
}


@dataclass
class FontStatus:
    name: str
    embedded: bool
    encoding: str
    has_tounicode: bool
    subtype: str
    needs_substitution: bool = False
    substitute: str = ""


def audit_page_fonts(page: pikepdf.Page) -> list[FontStatus]:
    """Check every font referenced by a page."""
    results = []
    page_obj = page.obj
    resources = page_obj.get("/Resources")
    if resources is None:
        return results
    fonts = resources.get("/Font")
    if fonts is None:
        return results

    for name in fonts.keys():
        font_ref = fonts[name]
        try:
            font = pikepdf.Object.parse(bytes(font_ref)) if not hasattr(font_ref, 'get') else font_ref
        except Exception:
            font = font_ref

        base_font = str(font.get("/BaseFont", "Unknown"))
        # Strip leading /
        if base_font.startswith("/"):
            base_font = base_font[1:]

        status = FontStatus(
            name=base_font,
            embedded=_has_valid_font_stream(font),
            encoding=str(font.get("/Encoding", "None")),
            has_tounicode="/ToUnicode" in font,
            subtype=str(font.get("/Subtype", "Unknown")),
        )

        if not status.embedded:
            status.needs_substitution = True
            status.substitute = resolve_substitution(base_font, font)
            log.warning(
                "Font '%s' not embedded, substituting '%s'",
                base_font,
                status.substitute,
            )

        results.append(status)

    return results


def audit_document_fonts(pdf: pikepdf.Pdf) -> dict[int, list[FontStatus]]:
    """Audit fonts across all pages."""
    result = {}
    for i, page in enumerate(pdf.pages):
        page_fonts = audit_page_fonts(page)
        if page_fonts:
            result[i] = page_fonts
    return result


def _has_valid_font_stream(font) -> bool:
    """Check if the font has a valid embedded font program."""
    descriptor = font.get("/FontDescriptor")
    if descriptor is None:
        return False
    for key in ["/FontFile", "/FontFile2", "/FontFile3"]:
        if key in descriptor:
            try:
                stream = descriptor[key]
                return len(bytes(stream)) > 0
            except Exception:
                continue
    return False


def resolve_substitution(base_font_name: str, font_obj=None) -> str:
    """Find the best substitution font for a missing font."""
    # Try exact match
    clean_name = base_font_name.replace("/", "")
    if clean_name in FONT_SUBSTITUTION:
        return FONT_SUBSTITUTION[clean_name]

    # Try without weight/style suffix
    for known, sub in FONT_SUBSTITUTION.items():
        if clean_name.startswith(known):
            weight_style = _resolve_weight_and_style(clean_name, font_obj)
            base_sub = sub.split("-")[0]  # e.g. "NotoSans"
            return f"{base_sub}{weight_style}" if weight_style else sub

    # Classify by subtype/name heuristics
    lower = clean_name.lower()
    if any(kw in lower for kw in ("mono", "courier", "consol", "fixed")):
        return "NotoSansMono"
    if any(kw in lower for kw in ("serif", "times", "roman", "garamond", "georgia", "palat")):
        return "NotoSerif"

    # Default to sans-serif
    return "NotoSans"


def _resolve_weight_and_style(base_font_name: str, font_obj=None) -> str:
    """Determine bold/italic from font name heuristics and descriptor flags."""
    lower = base_font_name.lower()
    is_italic = "italic" in lower or "oblique" in lower
    is_bold = "bold" in lower or "black" in lower

    if font_obj is not None:
        descriptor = font_obj.get("/FontDescriptor")
        if descriptor is not None:
            flags = int(descriptor.get("/Flags", 0))
            if flags & (1 << 6):
                is_italic = True

    if is_bold and is_italic:
        return "-BoldItalic"
    elif is_bold:
        return "-Bold"
    elif is_italic:
        return "-Italic"
    return ""
