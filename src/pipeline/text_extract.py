"""Multi-tier text extraction pipeline.

Tier 1: pdfium (fast)
Tier 2: pdfminer.six (deep encoding/CMap resolution)
Tier 3: fonttools glyph name → Unicode mapping
Tier 4: Tesseract OCR (last resort)
"""
from __future__ import annotations

import io
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

import pypdfium2 as pdfium

log = logging.getLogger("pdfeditor.pipeline")


@dataclass
class TextChar:
    """A single character with its position on the page."""

    char: str
    x: float  # left edge in PDF points
    y: float  # top edge in PDF points
    w: float  # width
    h: float  # height


@dataclass
class TextSpan:
    """A run of text with a bounding box."""

    text: str
    x: float
    y: float
    w: float
    h: float


@dataclass
class PageText:
    """Extracted text for a single page."""

    page_index: int
    text: str  # full plain text
    chars: list[TextChar] = field(default_factory=list)
    method: str = ""  # which extraction tier produced this


# ── Tier 1: pdfium ──────────────────────────────────────────────────────────

def extract_pdfium(doc: pdfium.PdfDocument, page_index: int) -> PageText | None:
    """Fast text extraction using pdfium's built-in text API."""
    # Serialize all pdfium access to avoid segfaults from concurrent use
    from src.viewer.page_renderer import _render_lock

    try:
        with _render_lock:
            page = doc[page_index]
            textpage = page.get_textpage()
            text = textpage.get_text_bounded()

            if not text or not text.strip():
                return None

            # Extract character positions
            chars = []
            n = textpage.count_chars()
            for i in range(n):
                ch = textpage.get_text_range(i, 1)
                if not ch:
                    continue
                try:
                    rect = textpage.get_charbox(i)
                    chars.append(TextChar(
                        char=ch,
                        x=rect[0],
                        y=rect[3],  # top
                        w=rect[2] - rect[0],
                        h=rect[3] - rect[1],
                    ))
                except Exception:
                    chars.append(TextChar(char=ch, x=0, y=0, w=0, h=0))

        log.info("Page %d: pdfium extracted %d chars", page_index, len(text))
        return PageText(page_index=page_index, text=text, chars=chars, method="pdfium")

    except Exception as exc:
        log.debug("Page %d: pdfium text extraction failed: %s", page_index, exc)
        return None


# ── Tier 2: pdfminer.six ────────────────────────────────────────────────────

def extract_pdfminer(pdf_path: str | Path, page_index: int) -> PageText | None:
    """Deep text extraction with full CMap and encoding resolution."""
    try:
        from pdfminer.high_level import extract_pages
        from pdfminer.layout import LAParams, LTChar, LTTextBox, LTTextLine

        laparams = LAParams()
        chars = []
        text_parts = []

        for i, page_layout in enumerate(extract_pages(str(pdf_path), laparams=laparams)):
            if i != page_index:
                continue

            for element in page_layout:
                if isinstance(element, LTTextBox):
                    for line in element:
                        if isinstance(line, LTTextLine):
                            text_parts.append(line.get_text())
                            for char in line:
                                if isinstance(char, LTChar):
                                    chars.append(TextChar(
                                        char=char.get_text(),
                                        x=char.x0,
                                        y=char.y1,  # top in PDF coords
                                        w=char.width,
                                        h=char.height,
                                    ))
            break  # only process the target page

        text = "".join(text_parts)
        if not text.strip():
            return None

        log.info("Page %d: pdfminer extracted %d chars", page_index, len(text))
        return PageText(page_index=page_index, text=text, chars=chars, method="pdfminer")

    except Exception as exc:
        log.debug("Page %d: pdfminer extraction failed: %s", page_index, exc)
        return None


# ── Tier 3: fonttools glyph name mapping ─────────────────────────────────────

def extract_fonttools(pdf_path: str | Path, page_index: int) -> PageText | None:
    """Extract text by mapping glyph names to Unicode via Adobe Glyph List."""
    try:
        import pikepdf
        from fonttools.agl import toUnicode as agl_to_unicode
    except ImportError:
        try:
            import pikepdf
            from fontTools.agl import toUnicode as agl_to_unicode
        except ImportError:
            log.debug("fonttools not available for glyph name extraction")
            return None

    try:
        pdf = pikepdf.open(str(pdf_path))
        if page_index >= len(pdf.pages):
            pdf.close()
            return None

        page = pdf.pages[page_index]
        resources = page.get("/Resources")
        if resources is None:
            pdf.close()
            return None

        fonts_dict = resources.get("/Font")
        if fonts_dict is None:
            pdf.close()
            return None

        # Build glyph name → unicode mapping from all fonts on the page
        glyph_map: dict[str, str] = {}
        for font_name in fonts_dict.keys():
            font = fonts_dict[font_name]
            descriptor = font.get("/FontDescriptor")
            if descriptor is None:
                continue

            # Try to extract font program and read glyph names
            for key in ["/FontFile", "/FontFile2", "/FontFile3"]:
                if key not in descriptor:
                    continue
                try:
                    from fontTools.ttLib import TTFont

                    stream = descriptor[key]
                    font_data = bytes(stream)
                    tt = TTFont(io.BytesIO(font_data))

                    # Get glyph names and map via AGL
                    glyph_order = tt.getGlyphOrder()
                    for gname in glyph_order:
                        if gname == ".notdef":
                            continue
                        uni = agl_to_unicode(gname)
                        if uni:
                            glyph_map[gname] = uni
                    tt.close()
                except Exception:
                    continue

        pdf.close()

        if not glyph_map:
            return None

        # We have a glyph map but no positioned text -- return the mapping info
        # This is mainly useful as metadata for other extraction methods
        text = "".join(glyph_map.values())
        if not text.strip():
            return None

        log.info("Page %d: fonttools mapped %d glyphs", page_index, len(glyph_map))
        return PageText(page_index=page_index, text=text, chars=[], method="fonttools")

    except Exception as exc:
        log.debug("Page %d: fonttools extraction failed: %s", page_index, exc)
        return None


# ── Tier 4: Tesseract OCR ───────────────────────────────────────────────────

def extract_ocr(
    doc: pdfium.PdfDocument,
    page_index: int,
    lang: str = "eng",
    dpi: int = 300,
) -> PageText | None:
    """OCR fallback: render page as image, preprocess, run Tesseract."""
    try:
        import cv2
        import numpy as np
        import pytesseract
        from PIL import Image
    except ImportError as exc:
        log.debug("OCR dependencies not available: %s", exc)
        return None

    try:
        from src.viewer.page_renderer import _render_lock

        # Render page at high DPI (serialized with other pdfium access)
        with _render_lock:
            page = doc[page_index]
            scale = dpi / 72.0
            bitmap = page.render(scale=scale)
            pil_img = bitmap.to_pil()

        # Convert to OpenCV format for preprocessing
        img_array = np.array(pil_img.convert("RGB"))
        img_cv = cv2.cvtColor(img_array, cv2.COLOR_RGB2BGR)

        # Preprocessing pipeline
        gray = cv2.cvtColor(img_cv, cv2.COLOR_BGR2GRAY)

        # Deskew
        gray = _deskew(gray)

        # Adaptive threshold for binarization
        binary = cv2.adaptiveThreshold(
            gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 11, 2
        )

        # Denoise with morphological opening
        kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (2, 2))
        cleaned = cv2.morphologyEx(binary, cv2.MORPH_OPEN, kernel)

        # Run Tesseract
        ocr_text = pytesseract.image_to_string(
            Image.fromarray(cleaned),
            lang=lang,
            config="--psm 3 --oem 1",
        )

        if not ocr_text.strip():
            return None

        log.info("Page %d: OCR extracted %d chars", page_index, len(ocr_text))
        return PageText(page_index=page_index, text=ocr_text, chars=[], method="ocr")

    except Exception as exc:
        log.debug("Page %d: OCR failed: %s", page_index, exc)
        return None


def _deskew(image):
    """Detect and correct skew angle using Hough line transform."""
    import cv2
    import numpy as np

    edges = cv2.Canny(image, 50, 150, apertureSize=3)
    lines = cv2.HoughLinesP(edges, 1, np.pi / 180, threshold=100, minLineLength=100, maxLineGap=10)

    if lines is None or len(lines) == 0:
        return image

    angles = []
    for line in lines:
        x1, y1, x2, y2 = line[0]
        angle = np.degrees(np.arctan2(y2 - y1, x2 - x1))
        if abs(angle) < 45:  # only consider near-horizontal lines
            angles.append(angle)

    if not angles:
        return image

    median_angle = np.median(angles)
    if abs(median_angle) < 0.5:  # skip trivial corrections
        return image

    h, w = image.shape[:2]
    center = (w // 2, h // 2)
    M = cv2.getRotationMatrix2D(center, median_angle, 1.0)
    rotated = cv2.warpAffine(image, M, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    return rotated


# ── Unified pipeline ────────────────────────────────────────────────────────

class TextExtractionPipeline:
    """Multi-tier text extraction with automatic fallback."""

    def __init__(self, pdf_path: str | Path, pdfium_doc: pdfium.PdfDocument) -> None:
        self._path = Path(pdf_path)
        self._pdfium_doc = pdfium_doc
        self._cache: dict[int, PageText] = {}

    def extract(self, page_index: int, force: bool = False) -> PageText:
        """Extract text for a page, using cached result if available."""
        if not force and page_index in self._cache:
            return self._cache[page_index]

        result = self._extract_with_fallback(page_index)
        self._cache[page_index] = result
        return result

    def _extract_with_fallback(self, page_index: int) -> PageText:
        # Tier 1: pdfium (fast)
        result = extract_pdfium(self._pdfium_doc, page_index)
        if result is not None:
            return result

        # Tier 2: pdfminer.six (deep)
        result = extract_pdfminer(self._path, page_index)
        if result is not None:
            return result

        # Tier 3: fonttools glyph names
        result = extract_fonttools(self._path, page_index)
        if result is not None:
            return result

        # Tier 4: OCR
        result = extract_ocr(self._pdfium_doc, page_index)
        if result is not None:
            return result

        # All failed
        log.warning("Page %d: all text extraction methods failed", page_index)
        return PageText(page_index=page_index, text="", method="none")

    def extract_all(self) -> dict[int, PageText]:
        """Extract text for all pages."""
        for i in range(len(self._pdfium_doc)):
            self.extract(i)
        return dict(self._cache)

    def search(self, query: str, case_sensitive: bool = False, whole_word: bool = False) -> list[SearchMatch]:
        """Search across all pages for the given query."""
        matches = []
        flags = 0 if case_sensitive else re.IGNORECASE

        if whole_word:
            pattern = re.compile(r'\b' + re.escape(query) + r'\b', flags)
        else:
            pattern = re.compile(re.escape(query), flags)

        for i in range(len(self._pdfium_doc)):
            page_text = self.extract(i)
            for m in pattern.finditer(page_text.text):
                matches.append(SearchMatch(
                    page_index=i,
                    start=m.start(),
                    end=m.end(),
                    text=m.group(),
                    chars=_get_chars_for_range(page_text, m.start(), m.end()),
                ))

        return matches

    def clear_cache(self) -> None:
        self._cache.clear()


@dataclass
class SearchMatch:
    """A single search match with location info."""

    page_index: int
    start: int  # character offset in page text
    end: int
    text: str
    chars: list[TextChar] = field(default_factory=list)


def _get_chars_for_range(page_text: PageText, start: int, end: int) -> list[TextChar]:
    """Get the TextChar objects corresponding to a character range."""
    if not page_text.chars:
        return []
    # Map text positions to char positions (they may not be 1:1 due to whitespace)
    result = []
    text_pos = 0
    for char in page_text.chars:
        if text_pos >= end:
            break
        if text_pos >= start:
            result.append(char)
        text_pos += len(char.char)
    return result
