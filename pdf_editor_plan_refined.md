# PDF Reader/Editor for Windows -- Complete Refined Development Plan

---

## Table of Contents

1. [Tech Stack](#1-tech-stack)
2. [Application Architecture](#2-application-architecture)
3. [Robust Parsing Pipeline](#3-robust-parsing-pipeline)
4. [Text Extraction Pipeline](#4-text-extraction-pipeline)
5. [Font Handling](#5-font-handling)
6. [Core Features](#6-core-features)
7. [Save Strategy](#7-save-strategy)
8. [Windows-Specific Concerns](#8-windows-specific-concerns)
9. [CI/CD Pipeline -- macOS Development to Windows .exe](#9-cicd-pipeline--macos-development-to-windows-exe)
10. [Error Reporting and Logging](#10-error-reporting-and-logging)
11. [Development Roadmap](#11-development-roadmap)
12. [Key Risks and Mitigations](#12-key-risks-and-mitigations)
13. [Conclusion](#13-conclusion)
14. [Appendix A: Complete Licensing Audit](#14-appendix-a-complete-licensing-audit)

---

## 1. Tech Stack

### 1.1 Licensing Warning

**PyMuPDF is AGPL-licensed.** Distributing a closed-source Windows `.exe` that links PyMuPDF requires a commercial license from Artifex. This plan defaults to `pdfium-python` (BSD) for rendering to avoid this issue entirely. If you go open-source or purchase a commercial license, PyMuPDF is an excellent rendering engine -- but make this licensing decision before writing any code.

### 1.2 Recommended Stack

| Layer | Technology | License | Notes |
|---|---|---|---|
| **Language** | Python 3.12+ | -- | Target 3.12 for performance gains; 3.11 is the minimum |
| **GUI Framework** | PySide6 (Qt6) | LGPL | Native Windows look and feel, rich widget set |
| **PDF Repair** | `pikepdf` (backed by QPDF C++ library) | MPL-2.0 | Best-in-class structural repair for corrupt PDFs |
| **PDF Rendering** | `pdfium-python` | BSD | Chrome's PDF engine; handles broken PDFs well, built-in font substitution |
| **Text Extraction (primary)** | `pdfium-python` text API | BSD | Fast, good for the majority of well-formed documents |
| **Text Extraction (deep)** | `pdfminer.six` | MIT | Granular encoding-level and CMap access for edge cases |
| **OCR** | Tesseract via `pytesseract` | Apache 2.0 | Bundle binary + tessdata language files for Windows |
| **Image Processing** | `Pillow` + `OpenCV` | BSD-like | OCR preprocessing: deskew, binarize, denoise |
| **Font Handling** | `fonttools` + Noto font bundle | MIT / OFL | Substitution matrix for missing or corrupt fonts |
| **Packaging** | Nuitka (preferred) or PyInstaller | MIT / GPL | Nuitka compiles to C for fewer antivirus false positives |

### 1.3 Why Nuitka Over PyInstaller

Nuitka compiles Python source code to C, then to native machine code. Compared to PyInstaller:

- **Faster startup and runtime** -- native compiled code vs. bundled interpreter
- **Significantly fewer antivirus false positives** -- this is a major pain point for PyInstaller-packaged applications
- **Smaller output size** in many cases
- **Trade-off:** Longer build times and slightly more complex build configuration

### 1.4 Alternative Stack: C++ / Qt6

Use the `mupdf` C API directly with Qt6 for the GUI. This provides maximum performance but at 3-5x higher development cost. Only justified if Python proves too slow for interactive editing of 500+ page documents after profiling. Not recommended for initial development.

---

## 2. Application Architecture

### 2.1 Threading Model

PDF repair and rendering are CPU-intensive operations. Without threading, the UI will freeze during these operations. A proper threading model is non-negotiable for a professional tool.

```
Main Thread (Qt event loop -- UI only, never blocks)
  |
  +-- DocumentLoader (QThread)
  |    \-- pikepdf open + repair --> emits progress signals to UI
  |
  +-- PageRendererPool (QThreadPool, 2-4 workers)
  |    \-- pdfium render at requested DPI --> emits QImage per page
  |
  +-- TextExtractor (QThread)
  |    \-- pdfminer / pdfium / OCR pipeline --> emits text per page
  |
  \-- SaveWorker (QThread)
       \-- pikepdf save --> emits completion or error signal
```

**Rules:**

- Never call pikepdf, pdfium, or Tesseract from the main thread.
- Use Qt signals/slots to communicate results back to the UI layer.
- Use `QThreadPool` + `QRunnable` for page rendering (naturally parallelizable).
- Alternatively, use `concurrent.futures.ThreadPoolExecutor` with a Qt signal bridge if you prefer the standard library API.

### 2.2 Memory Management

A 500-page PDF rendered at 300 DPI would consume multiple gigabytes of RAM. Active memory management is essential.

**Lazy page rendering:** Only render pages that are currently visible in the viewport, plus 2 pages of lookahead and 2 pages of lookbehind as a scrolling buffer.

**LRU render cache:** Cache approximately 20 rendered page images in memory. When the cache is full, evict the least-recently-viewed pages first.

**Multiple DPI tiers:** Render at different resolutions depending on context:

- Thumbnail sidebar: 72 DPI
- Main view (fit-to-width): 150 DPI
- Zoomed view: 300 DPI or native resolution

**pikepdf memory mapping:** `pikepdf.open()` uses memory-mapped file I/O by default, which is efficient. However, explicitly release extracted page objects after processing them to avoid holding unnecessary references.

**Image data lifecycle:** Rendered `QPixmap` and `QImage` objects should be explicitly deleted when evicted from cache. Do not rely on Python's garbage collector for large allocations, as it may delay freeing the memory.

### 2.3 Undo/Redo System

Essential for any editor application. Implement the command pattern from the very start of development -- retrofitting undo/redo into existing code is extremely painful.

```python
from abc import ABC, abstractmethod

class EditCommand(ABC):
    @abstractmethod
    def execute(self) -> None: ...

    @abstractmethod
    def undo(self) -> None: ...

    @abstractmethod
    def description(self) -> str: ...

class EditHistory:
    def __init__(self):
        self._undo_stack: list[EditCommand] = []
        self._redo_stack: list[EditCommand] = []

    def execute(self, cmd: EditCommand) -> None:
        cmd.execute()
        self._undo_stack.append(cmd)
        self._redo_stack.clear()  # new action invalidates redo history

    def undo(self) -> None:
        if self._undo_stack:
            cmd = self._undo_stack.pop()
            cmd.undo()
            self._redo_stack.append(cmd)

    def redo(self) -> None:
        if self._redo_stack:
            cmd = self._redo_stack.pop()
            cmd.execute()
            self._undo_stack.append(cmd)
```

Every user-facing operation -- annotation add/move/delete, page reorder/delete/insert, text edit -- becomes a command object. Plan for compound commands as well (for example, "move page 3 to position 7" is implemented as delete + insert wrapped in a single undoable unit).

---

## 3. Robust Parsing Pipeline

### 3.1 Document Open Pipeline

This pipeline runs when the user opens a file. The goal is to get something displayed on screen, even when the PDF is severely broken.

```
Input PDF file
  |
  v
Step 1: Attempt pikepdf.open(path, recover=True)
  +-- Success --> hold repaired PDF handle, proceed to Step 3
  \-- Failure --> proceed to Step 2

Step 2: Escalated repair attempts (tried sequentially)
  +-- 2a: pikepdf.open(path, recover=True, ignore_xref_streams=True)
  +-- 2b: Read raw bytes, scan for %%EOF markers, try opening
  |       from the last valid %%EOF offset
  +-- 2c: Binary-level stream rescue (see Section 3.2 below)
  \-- All fail --> report "unrecoverable" with diagnostic details

Step 3: Check for encryption
  +-- Not encrypted --> proceed to Step 4
  +-- Encrypted with empty password --> pikepdf.open(..., password="")
  \-- Encrypted with unknown password --> prompt user for password
       \-- Wrong password --> retry prompt up to 3 times

Step 4: Per-page render validation (using pdfium, on worker threads)
  For each page N:
  +-- pdfium renders successfully --> page_status[N] = "clean"
  +-- pdfium renders after pikepdf repair --> page_status[N] = "repaired"
  +-- pdfium fails --> try extracting embedded images from page streams
  |    using pikepdf, compositing with Pillow --> page_status[N] = "image_rescue"
  \-- All fail --> display blank page with error overlay --> page_status[N] = "unrecoverable"

Step 5: Build page status map and display document
  page_status: dict[int, Literal["clean", "repaired", "image_rescue", "ocr", "unrecoverable"]]
  --> Feed into the Robustness Dashboard UI component
```

### 3.2 Binary-Level Rescue

When QPDF/pikepdf cannot recover the file structure at all, attempt direct binary extraction from the raw file bytes. This is the last resort before declaring a file unrecoverable.

```python
import re
import zlib

def rescue_streams(raw_bytes: bytes) -> list[tuple[int, bytes]]:
    """Extract raw content streams from a structurally broken PDF."""
    results = []
    # Find all stream...endstream blocks in the raw binary
    for match in re.finditer(
        rb'(\d+)\s+(\d+)\s+obj.*?stream\r?\n(.*?)endstream',
        raw_bytes,
        re.DOTALL
    ):
        obj_num = int(match.group(1))
        stream_data = match.group(3)

        # Try multiple decompression strategies
        for wbits in [15, -15, 31, 0]:
            try:
                if wbits == 0:
                    decompressed = stream_data  # raw, uncompressed
                else:
                    decompressed = zlib.decompress(stream_data, wbits)
                results.append((obj_num, decompressed))
                break
            except zlib.error:
                continue
        else:
            # Store the raw stream even if decompression fails
            results.append((obj_num, stream_data))

    return results
```

**Decompression fallback strategy** (what each `wbits` value means):

| wbits value | Format | When it helps |
|---|---|---|
| `15` | Standard zlib (with header) | Correctly formed FlateDecode streams |
| `-15` | Raw deflate (no header) | Common in malformed PDFs that stripped the zlib header |
| `31` | Gzip format | Occasionally seen in non-standard PDF producers |
| `0` | Not compressed (use raw bytes) | PDFs that claim FlateDecode but are actually uncompressed |

**What to do with rescued streams:**

1. Identify image streams by looking for JPEG (FFD8), PNG (89504E47), or TIFF (4949/4D4D) magic bytes at the start of decompressed data. Display these as page images.
2. Identify page content streams and attempt to re-wrap them into a valid PDF structure using pikepdf's object construction API.
3. Extract any readable text directly from content stream operators (`Tj`, `TJ`, `'`, `"` operators in the PDF page description language).

### 3.3 Corrupt File Handling Details (pikepdf + QPDF)

The following table summarizes the specific repair capabilities that pikepdf/QPDF provides and that this pipeline leverages:

| Problem | pikepdf/QPDF Capability |
|---|---|
| Missing or corrupt xref table | `recover=True` rebuilds the xref table by scanning for objects |
| Broken linearization hints | QPDF de-linearizes automatically during repair |
| Invalid stream length declarations | QPDF recalculates lengths from actual stream data boundaries |
| Malformed FlateDecode streams | Detects and flags; combine with the manual decompression fallback above |
| Broken page tree (/Pages dictionary) | `recover=True` rebuilds the page tree from individually found page objects |
| Invalid PDF header or version string | QPDF tolerates malformed headers and fixes them on save |
| Duplicate object numbers | QPDF resolves conflicts using the most recent xref entry |
| Incremental update conflicts | Multiple xref sections with contradictory entries are resolved using the most recent valid entry |
| Circular object references | QPDF detects reference cycles and breaks them |
| Truncated file (incomplete download) | QPDF recovers as many complete objects as possible |

---

## 4. Text Extraction Pipeline

This pipeline runs on demand -- when the user searches for text, selects text, or copies text. It operates per-page, not per-document, to avoid unnecessary processing.

```
Page N (text extraction requested)
  |
  v
Attempt 1: pdfium text extraction (fast path)
  \-- pdfium extracts text with character positions
  \-- Returns non-empty text? --> done, return results

  |
  v
Attempt 2: pdfminer.six with full CMap resolution (deep path)
  +-- Check if /ToUnicode CMap exists and is valid --> use it directly
  +-- Check /Encoding + /Differences array --> reconstruct glyph-to-Unicode mapping
  +-- For CID fonts without any Unicode mapping:
  |    \-- Try Adobe CID-to-Unicode registry tables:
  |         Adobe-GB1  (Simplified Chinese)
  |         Adobe-Japan1  (Japanese)
  |         Adobe-Korea1  (Korean)
  |         Adobe-CNS1  (Traditional Chinese)
  |    \-- Ship these mapping tables as data files (~2 MB total)
  \-- Returns non-empty text? --> done, return results

  |
  v
Attempt 3: fonttools glyph name resolution
  +-- Extract the font program from /FontDescriptor
  +-- Parse glyph names from the font file
  +-- Map glyph names to Unicode codepoints via Adobe Glyph List (AGL)
  |    (for example: glyph name "Aacute" maps to U+00C1)
  \-- Returns non-empty text? --> done, return results

  |
  v
Attempt 4: OCR fallback (last resort)
  +-- Rasterize the page at 300 DPI using pdfium --> produces a PIL Image
  +-- Preprocess with OpenCV:
  |    +-- Convert to grayscale
  |    +-- Deskew (detect rotation angle via Hough line transform)
  |    +-- Binarize (adaptive Gaussian threshold)
  |    \-- Denoise (morphological opening to remove small noise)
  +-- Run Tesseract OCR with:
  |    +-- Page segmentation mode 3 (fully automatic layout analysis)
  |    +-- Language hint from document metadata or user preference
  |    \-- OEM mode 1 (LSTM neural network engine)
  \-- Return OCR text --> update page_status[N] = "ocr"
```

### 4.1 Encoding Edge Cases Reference Table

| Scenario | Strategy |
|---|---|
| `/ToUnicode` CMap present and valid | Use directly -- this is the most reliable source |
| `/ToUnicode` missing, `/Encoding` = `WinAnsiEncoding` | Map characters via the standard WinAnsi encoding table |
| `/ToUnicode` missing, `/Encoding` = `MacRomanEncoding` | Map characters via the standard MacRoman encoding table |
| `/ToUnicode` missing, `/Encoding` = `Identity-H` with CID font | Look up CID-to-Unicode from the Adobe registry tables based on /CIDSystemInfo |
| `/ToUnicode` present but maps to Private Use Area (U+E000-U+F8FF) | Attempt glyph name mapping via fonttools + AGL; fall back to OCR if that also fails |
| Custom `/Encoding` with `/Differences` array | Start from the declared base encoding, then apply the /Differences overrides |
| No encoding information present at all | Try glyph name to Unicode mapping via AGL; fall back to OCR |
| `/Encoding` = `StandardEncoding` | Map via the PDF Standard Encoding table (different from WinAnsi) |

---

## 5. Font Handling

### 5.1 Font Detection

On document open (or on demand per page), audit every font referenced by the page to determine its status:

```python
from dataclasses import dataclass

@dataclass
class FontStatus:
    name: str           # /BaseFont value
    embedded: bool      # True if font program is present and non-empty
    encoding: str       # /Encoding value or "None"
    has_tounicode: bool # Whether /ToUnicode CMap exists
    subtype: str        # /Type1, /TrueType, /CIDFontType0, etc.
    needs_substitution: bool = False

def audit_page_fonts(page) -> list[FontStatus]:
    """Check every font referenced by a page."""
    results = []
    fonts = page.get("/Resources", {}).get("/Font", {})
    for name, font_ref in fonts.items():
        font = font_ref  # resolve indirect reference
        status = FontStatus(
            name=str(font.get("/BaseFont", "Unknown")),
            embedded=has_valid_font_stream(font),
            encoding=str(font.get("/Encoding", "None")),
            has_tounicode="/ToUnicode" in font,
            subtype=str(font.get("/Subtype", "Unknown")),
        )
        if not status.embedded:
            status.needs_substitution = True
        results.append(status)
    return results

def has_valid_font_stream(font) -> bool:
    """Check if the font has a valid embedded font program."""
    descriptor = font.get("/FontDescriptor", {})
    for key in ["/FontFile", "/FontFile2", "/FontFile3"]:
        if key in descriptor:
            stream = descriptor[key]
            return len(bytes(stream)) > 0
    return False
```

### 5.2 Substitution Matrix

```python
FONT_SUBSTITUTION = {
    # --- Exact name matches for the most common PDF fonts ---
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

    # --- Generic family fallback ---
    "serif": "NotoSerif",
    "sans-serif": "NotoSans",
    "monospace": "NotoSansMono",

    # --- Script-based fallback (detected from /CIDSystemInfo Registry-Ordering) ---
    "Adobe-GB1": "NotoSansCJKsc",       # Simplified Chinese
    "Adobe-CNS1": "NotoSansCJKtc",      # Traditional Chinese
    "Adobe-Japan1": "NotoSansCJKjp",    # Japanese
    "Adobe-Korea1": "NotoSansCJKkr",    # Korean
    "Arabic": "NotoSansArabic",
    "Devanagari": "NotoSansDevanagari",
    "Hebrew": "NotoSansHebrew",
    "Thai": "NotoSansThai",
}

def resolve_weight_and_style(base_font_name: str, descriptor: dict) -> str:
    """Determine bold/italic from the font name heuristics and /FontDescriptor flags."""
    flags = descriptor.get("/Flags", 0)
    is_italic = bool(flags & (1 << 6)) or "italic" in base_font_name.lower() or "oblique" in base_font_name.lower()
    is_bold = "bold" in base_font_name.lower() or "black" in base_font_name.lower()

    if is_bold and is_italic:
        return "-BoldItalic"
    elif is_bold:
        return "-Bold"
    elif is_italic:
        return "-Italic"
    return ""  # Regular weight
```

### 5.3 Bundled Fonts

Ship these font files with the application installer:

| Font Family | Script Coverage | Approximate Size |
|---|---|---|
| Noto Sans (Regular, Bold, Italic, BoldItalic) | Latin, Cyrillic, Greek | ~2 MB |
| Noto Serif (Regular, Bold, Italic, BoldItalic) | Latin, Cyrillic, Greek | ~2 MB |
| Noto Sans Mono (Regular, Bold) | Latin, Cyrillic, Greek | ~1 MB |
| Noto Sans CJK SC/TC/JP/KR (Regular only) | CJK Unified Ideographs | ~60 MB total |
| Noto Sans Arabic (Regular) | Arabic script | ~0.5 MB |
| Noto Sans Devanagari (Regular) | Devanagari script | ~0.3 MB |
| Noto Sans Hebrew (Regular) | Hebrew script | ~0.2 MB |
| Noto Sans Thai (Regular) | Thai script | ~0.2 MB |

**Size optimization:** If CJK support is not needed for your initial target audience, defer CJK fonts to a downloadable "language pack" that users can install separately. This keeps the base installer under 50 MB. The application should detect when a CJK font is needed but not installed and prompt the user to download the language pack.

---

## 6. Core Features

### 6.1 Viewing

- Smooth scrolling with lazy page rendering (only visible pages plus a small buffer)
- Thumbnail sidebar generated at 72 DPI with lazy loading
- Zoom modes: fit-to-width, fit-to-page, percentage (25% to 400%), mouse scroll wheel zoom
- Page rotation: 90-degree increments, per page or for the entire document
- View modes: single page, continuous scroll, dual-page (book mode)
- Dark mode / night reading mode (color inversion or sepia filter applied at the rendering layer)
- Keyboard navigation: Page Up/Down, Home/End, Ctrl+G (go to specific page number)
- Recent files list in File menu

### 6.2 Editing

- Text annotations (sticky notes, free text boxes)
- Highlighting with configurable color
- Underline and strikethrough text markup
- Drawing tools: freehand pen, rectangles, circles/ellipses, arrows, straight lines
- Configurable stroke color, fill color, line width for all drawing tools
- Add images to pages (stamp/watermark functionality)
- Form filling: detect AcroForm fields and allow the user to fill them in
- All edit operations are implemented as command objects and go through the undo/redo system
- Ctrl+Z for undo, Ctrl+Y or Ctrl+Shift+Z for redo

### 6.3 Page Management

- Reorder pages via drag-and-drop in the thumbnail sidebar
- Delete pages (with undo support)
- Extract selected pages to a new PDF file
- Insert pages from another PDF file at a specified position
- Rotate individual pages independently
- Duplicate a page

### 6.4 Search

- Ctrl+F opens an in-document text search bar
- Searches across all pages using the text extraction pipeline
- Highlights all matches in the rendered view with the current match distinguished
- Next/previous match navigation with keyboard shortcuts (Enter / Shift+Enter or F3 / Shift+F3)
- Optional case-sensitive and whole-word match toggles

### 6.5 Robustness Dashboard

A status bar or collapsible panel that shows per-page document health:

- **Green indicator:** Page rendered cleanly from original PDF source
- **Yellow indicator:** Page was repaired by pikepdf before rendering
- **Orange indicator:** Text was recovered via OCR (original text extraction failed)
- **Red indicator:** Page could not be fully recovered; content may be missing or degraded

Clicking any status badge opens a detail popup showing: what was detected as broken, what repair steps were attempted, and what succeeded or failed. This information is also written to the log file.

### 6.6 Print Support

- File > Print menu option using `QPrinter` and `QPrintDialog`
- Renders each page to the printer at the printer's native DPI
- Supports page range selection, number of copies, and orientation settings
- Print preview dialog via `QPrintPreviewDialog`

---

## 7. Save Strategy

### 7.1 File Safety

**Never write directly to the original source file.** The save process must be:

1. Write the modified PDF to a temporary file in the same directory as the original.
2. Optionally create a backup: rename `document.pdf` to `document.pdf.bak`.
3. Atomically replace the original with the temp file using `os.replace(temp_path, original_path)`. On Windows NTFS, `os.replace()` is atomic.
4. On save failure (disk full, permission denied, etc.), the original file remains completely intact.

### 7.2 Incremental vs. Full Save

**Incremental save (append to end of PDF):** Use for annotations and form fills. This is fast, produces a small file size increase, and preserves digital signatures on unmodified pages. pikepdf supports incremental saves.

**Full rewrite save:** Required for page manipulation operations (reorder, delete, insert). Warn the user that this will invalidate any digital signatures. Use pikepdf's full save with `linearize=True` for optimized web viewing, or `linearize=False` for maximum compatibility.

**"Save As" to a new file:** Always performs a full rewrite to the new path.

### 7.3 Preserve What You Don't Understand

PDFs can contain features beyond basic page content: JavaScript actions, embedded file attachments, 3D content, multimedia annotations, XML forms (XFA), digital signatures, tagged structure for accessibility, optional content groups (layers), and more. The application should preserve all of these features when saving, even if it does not understand or display them.

pikepdf preserves unknown dictionary keys and stream data by default when copying page objects. Verify that this preservation holds for each editing feature you implement. Never strip unknown keys from PDF dictionaries -- they may be essential for the document's intended use.

### 7.4 Digital Signature Handling

- On file open, detect `/Sig` fields in the document's AcroForm dictionary.
- Display the signature status in the UI (for example, a lock icon in the toolbar with "Signed" / "Unsigned" label).
- Before performing any save operation that modifies page content, display a warning dialog: "This document contains digital signatures. Saving changes will invalidate them. Do you want to continue?"
- For incremental saves that only add new annotations without modifying existing content, signatures on the original content may remain technically valid. However, test this behavior carefully and conservatively -- if in doubt, warn the user.

---

## 8. Windows-Specific Concerns

### 8.1 File Locking

Windows locks files that are opened by other processes, unlike Unix systems. The application must handle this gracefully:

```python
import shutil
import tempfile

def open_pdf_safely(path: str):
    """Open a PDF, falling back to a temp copy if the file is locked."""
    try:
        return pikepdf.open(path)
    except PermissionError:
        # File is locked by another process -- work from a copy
        temp_path = tempfile.mktemp(suffix=".pdf")
        shutil.copy2(path, temp_path)
        pdf = pikepdf.open(temp_path)
        # Track temp_path for cleanup when the document is closed
        return pdf
```

Display a notice to the user when working from a copy so they understand that saving back to the original may also fail.

### 8.2 High DPI and Display Scaling

Qt6 handles high DPI displays much better than Qt5, but explicit configuration is still recommended:

```python
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

# Call before creating the QApplication instance
QApplication.setHighDpiScaleFactorRoundingPolicy(
    Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
)
```

**Testing requirements:** Test the application at 100%, 125%, 150%, 200%, and 300% display scaling. Common issues include:

- Blurry toolbar icons (solution: use SVG icons, not PNG)
- Misaligned layouts in custom widgets
- Text clipping in fixed-size UI elements
- Incorrect mouse coordinates in custom-painted views

### 8.3 Long File Paths

Windows has a 260-character path limit by default (`MAX_PATH`). PDF files downloaded from the web or stored in deeply nested folder structures can exceed this.

Options:

1. Enable long path support in the application manifest by setting `longPathAware` to true.
2. Prefix all file paths with `\\?\` when calling Win32 API functions.
3. At minimum, detect when a path is near the 260-character limit and display a warning to the user.

### 8.4 Installer

Ship a proper installer rather than a raw folder of files. Users expect a standard installation experience on Windows.

**Recommended: Inno Setup** -- free, mature, widely trusted, and highly scriptable.

The installer should:

- Allow the user to choose the installation directory
- Optionally register `.pdf` file association (user-prompted, not forced)
- Create Start Menu shortcuts and an optional Desktop shortcut
- Include a proper uninstaller that cleanly removes all installed files
- Install the Visual C++ redistributable if needed (a Qt6 dependency)
- Detect and warn about any previous installation

**Alternative options:**

- NSIS -- also free, more powerful scripting but steeper learning curve
- MSIX -- modern Windows packaging format, required for Microsoft Store distribution

### 8.5 Code Signing

Code signing is practically mandatory for distributing a Windows executable to end users. Without code signing:

- Windows SmartScreen displays a prominent "Windows protected your PC" warning that blocks execution
- Some corporate and enterprise environments block unsigned executables entirely
- Users lose trust in the application

**Certificate options:**

| Type | Cost | SmartScreen Behavior |
|---|---|---|
| EV (Extended Validation) | ~$300-500/year, requires hardware token | Instant full SmartScreen trust from day one |
| OV (Organization Validation) | ~$200-400/year | Immediate trust in most cases |
| Certum open-source certificate | ~$30/year | Requires building SmartScreen reputation over time through download volume |

**Recommendation:** Start with an OV certificate. Upgrade to EV if SmartScreen warnings persist after initial distribution.

### 8.6 Auto-Update Mechanism

Users expect desktop applications to update themselves. Options:

**Custom implementation:** On application startup, check a version endpoint (a simple JSON file hosted on your server or GitHub Releases API). If a newer version is available, download the new installer and prompt the user to install it.

**WinSparkle:** A C library (with Python bindings available) that provides a complete auto-update UI and update flow, modeled after the macOS Sparkle framework.

**MSIX auto-update:** If distributing via MSIX, Windows handles auto-updates natively through the Store or sideload channels.

---

## 9. CI/CD Pipeline -- macOS Development to Windows .exe

### 9.1 Development Workflow

All business logic and PDF pipeline code is pure Python using cross-platform libraries. This means:

- Develop and test locally on macOS using PySide6 (the UI will look slightly different from Windows but is functionally identical)
- Run `pytest` locally on macOS for unit tests covering PDF parsing, text extraction, repair pipeline logic, and font handling
- Push commits to GitHub, which triggers the Windows CI pipeline
- The CI pipeline builds the Windows executable and runs automated tests on Windows
- For Windows-specific UI testing, use a Windows VM (Parallels or UTM on Apple Silicon)

### 9.2 GitHub Actions Workflow

```yaml
# .github/workflows/build-windows.yml
name: Build Windows Executable

on:
  push:
    tags: ["v*"]          # Automatically build on version tags
  workflow_dispatch:       # Allow manual trigger for testing

jobs:
  build-windows:
    runs-on: windows-latest

    steps:
      - name: Check out source code
        uses: actions/checkout@v4

      - name: Set up Python
        uses: actions/setup-python@v5
        with:
          python-version: "3.12"
          cache: "pip"

      - name: Install Python dependencies
        run: |
          pip install -r requirements.txt
          pip install nuitka ordered-set zstandard

      - name: Install Tesseract OCR via Chocolatey
        run: choco install tesseract --no-progress -y

      - name: Download bundled fonts
        run: python scripts/download_fonts.py --output fonts/

      - name: Download Tesseract language data files
        run: python scripts/download_tessdata.py --langs eng,fra,deu,spa,chi_sim,jpn,kor --output tessdata/

      - name: Build executable with Nuitka
        run: >
          python -m nuitka
          --standalone
          --onefile
          --windows-console-mode=disable
          --enable-plugin=pyside6
          --include-data-dir=fonts=fonts
          --include-data-dir=tessdata=tessdata
          --windows-icon-from-ico=assets/icon.ico
          --output-filename=PDFEditor.exe
          --assume-yes-for-downloads
          main.py

      - name: Sign executable with code signing certificate
        if: env.HAS_CERT == 'true'
        env:
          HAS_CERT: ${{ secrets.CODE_SIGN_CERT_PFX != '' }}
        run: |
          [System.Convert]::FromBase64String("${{ secrets.CODE_SIGN_CERT_PFX }}") | Set-Content -Path cert.pfx -Encoding Byte
          & "C:\Program Files (x86)\Windows Kits\10\bin\x64\signtool.exe" sign /f cert.pfx /p "${{ secrets.CODE_SIGN_PASSWORD }}" /tr http://timestamp.digicert.com /td sha256 /fd sha256 PDFEditor.exe
          Remove-Item cert.pfx

      - name: Build installer with Inno Setup
        run: iscc installer.iss

      - name: Upload installer artifact
        uses: actions/upload-artifact@v4
        with:
          name: PDFEditor-Windows-${{ github.ref_name }}
          path: Output/PDFEditor-Setup.exe

      - name: Create GitHub Release
        if: startsWith(github.ref, 'refs/tags/v')
        uses: softprops/action-gh-release@v2
        with:
          files: Output/PDFEditor-Setup.exe
          generate_release_notes: true

  test-windows:
    runs-on: windows-latest
    needs: build-windows

    steps:
      - name: Check out source code
        uses: actions/checkout@v4

      - name: Set up Python
        uses: actions/setup-python@v5
        with:
          python-version: "3.12"
          cache: "pip"

      - name: Install test dependencies
        run: pip install -r requirements-test.txt

      - name: Run unit tests
        run: pytest tests/ -v --tb=short

      - name: Download built installer
        uses: actions/download-artifact@v4
        with:
          name: PDFEditor-Windows-${{ github.ref_name }}

      - name: Smoke test -- installer runs and app launches
        run: |
          Start-Process -FilePath ".\PDFEditor-Setup.exe" -ArgumentList "/VERYSILENT" -Wait
          $process = Start-Process -FilePath "$env:LOCALAPPDATA\PDFEditor\PDFEditor.exe" -ArgumentList "--smoke-test" -Wait -PassThru
          if ($process.ExitCode -ne 0) { throw "Smoke test failed with exit code $($process.ExitCode)" }
        timeout-minutes: 5
```

### 9.3 Test Corpus

Build and maintain a corpus of test PDF files. This is critical for a tool whose core value proposition is handling broken documents. Run the full corpus on every CI build.

**Directory structure:**

```
tests/
  corpus/
    clean/              # Well-formed reference PDFs for baseline testing
    corrupt_xref/       # PDFs with broken cross-reference tables
    corrupt_stream/     # PDFs with malformed content streams
    missing_fonts/      # PDFs referencing fonts that are not embedded
    broken_encoding/    # PDFs with wrong or missing ToUnicode CMaps
    encrypted/          # Password-protected PDFs (include passwords in test config)
    scanned/            # Image-only pages for testing the OCR pipeline
    incremental/        # PDFs with multiple incremental save appends
    oversized/          # 500+ page documents for performance testing
    signed/             # Digitally signed documents
    forms/              # PDFs with AcroForm fields
    cjk/                # PDFs with CJK text and fonts
```

**Sources for broken PDFs:**

- QPDF's own test suite files (public, well-categorized)
- Poppler's test corpus (https://gitlab.freedesktop.org/poppler/test)
- pdf.js issue tracker attachments from Mozilla
- Manually corrupted files: truncate at various byte offsets, flip random bytes, strip the xref section, remove font streams
- Real-world files contributed by early users (with their permission)

**Automated corpus test:**

```python
import glob
import pytest

@pytest.mark.parametrize(
    "pdf_path",
    glob.glob("tests/corpus/**/*.pdf", recursive=True)
)
def test_open_and_render_first_page(pdf_path):
    """Every file in the test corpus must open without crashing
    and render at least the first page to an image."""
    doc = open_document(pdf_path)  # your full open pipeline
    assert doc is not None, f"Failed to open {pdf_path}"
    img = doc.render_page(0, dpi=72)
    assert img is not None, f"Failed to render page 1 of {pdf_path}"
    assert img.width() > 0 and img.height() > 0
```

---

## 10. Error Reporting and Logging

For a tool whose primary purpose is handling broken PDFs, comprehensive logging is essential for debugging issues and continuously improving the repair pipeline.

### 10.1 Logging Configuration

```python
import logging
import os
from pathlib import Path

# Store logs in the standard Windows application data directory
LOG_DIR = Path(os.environ.get("APPDATA", ".")) / "PDFEditor" / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)

logging.basicConfig(
    handlers=[
        logging.handlers.RotatingFileHandler(
            LOG_DIR / "pdfeditor.log",
            maxBytes=5 * 1024 * 1024,  # 5 MB per log file
            backupCount=3,             # Keep 3 rotated files
            encoding="utf-8",
        ),
        logging.StreamHandler(),  # Console output during development
    ],
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)

# Create module-specific loggers
pipeline_log = logging.getLogger("pdfeditor.pipeline")
render_log = logging.getLogger("pdfeditor.render")
save_log = logging.getLogger("pdfeditor.save")
```

### 10.2 What to Log

```python
# During file open:
pipeline_log.info("Opening %s (%.1f MB)", path, os.path.getsize(path) / 1e6)
pipeline_log.info("pikepdf.open succeeded with recover=True")
pipeline_log.warning("xref table corrupt -- pikepdf rebuilt %d objects", obj_count)
pipeline_log.warning("Page %d: font '%s' not embedded, substituting '%s'", page, font, sub)

# During rendering:
render_log.info("Rendering page %d at %d DPI", page_num, dpi)
render_log.error("Page %d render failed: %s", page_num, error_message)
render_log.info("Page %d: fell back to image rescue", page_num)

# During text extraction:
pipeline_log.info("Page %d: pdfium text extraction returned %d characters", page, len(text))
pipeline_log.info("Page %d: falling back to pdfminer.six", page)
pipeline_log.info("Page %d: falling back to OCR", page)

# During save:
save_log.info("Saving to %s (incremental=%s)", path, incremental)
save_log.error("Save failed: %s", error_message)
```

### 10.3 Diagnostic Report Export

Include an "Export Diagnostic Report" button in the Help menu. When clicked, it bundles the following into a ZIP file:

- The most recent log file (with file paths anonymized to just filenames)
- PDF metadata from the currently open document (page count, fonts used, encryption status, producer string) -- no actual content
- System information: Windows version, display scaling factor, available RAM, Python version, library versions
- The page status map for the current document

This allows users to submit actionable bug reports without needing to share their actual PDF files (which may contain sensitive content).

---

## 11. Development Roadmap

### Phase 1: Viewer Core

**Goal:** A functional PDF viewer that can open and display well-formed PDF files smoothly.

- [ ] PySide6 main window with menu bar, toolbar, thumbnail sidebar, and main page viewport
- [ ] pdfium-based page rendering running on background worker threads
- [ ] LRU page cache with configurable size (default: 20 pages)
- [ ] Smooth continuous scrolling with lazy page rendering
- [ ] Zoom modes: fit-to-width, fit-to-page, and percentage slider
- [ ] Page rotation in 90-degree increments
- [ ] Keyboard navigation: Page Up/Down, Home/End, Ctrl+G (go to page)
- [ ] File open dialog with recent files list
- [ ] Basic error handling for files that fail to open

### Phase 2: Repair Pipeline

**Goal:** Handle broken, corrupt, and problematic PDFs gracefully.

- [ ] pikepdf `recover=True` integration in the document open flow
- [ ] Escalated repair: `ignore_xref_streams`, %%EOF scanning, binary stream rescue
- [ ] Encrypted PDF handling with password prompt dialog
- [ ] Per-page status map tracking repair state
- [ ] Robustness Dashboard UI showing per-page health indicators
- [ ] Font detection and substitution matrix with bundled Noto fonts
- [ ] Build initial test corpus with 50+ broken PDF files
- [ ] Automated corpus tests running in CI

### Phase 3: Text and Search

**Goal:** Reliable text extraction and in-document search, even for problematic files.

- [ ] pdfium-based text extraction (fast path)
- [ ] pdfminer.six deep extraction with CMap resolution (fallback path)
- [ ] fonttools glyph name to Unicode mapping (second fallback)
- [ ] Tesseract OCR integration with OpenCV preprocessing (last resort)
- [ ] Ctrl+F search across all pages with match highlighting
- [ ] Search result navigation (next/previous)
- [ ] Text selection and copy-to-clipboard in the rendered view

### Phase 4: Editing

**Goal:** A complete annotation and page management toolkit.

- [ ] Undo/redo command system (EditHistory class and command objects)
- [ ] Text annotations: sticky notes and free text boxes
- [ ] Markup tools: highlighting, underline, strikethrough
- [ ] Drawing tools: freehand, rectangles, circles, arrows, lines
- [ ] Add image to page (stamp/watermark)
- [ ] AcroForm field detection and form filling
- [ ] Page management: reorder, delete, extract, insert, duplicate, rotate
- [ ] Incremental save for annotation-only changes
- [ ] Full save for page manipulation changes
- [ ] Digital signature detection and invalidation warnings

### Phase 5: Polish and Ship

**Goal:** A professional, distributable Windows application.

- [ ] Print support via QPrinter and QPrintDialog
- [ ] High DPI testing and fixes at 100%, 125%, 150%, 200%, 300% scaling
- [ ] SVG icons for all toolbar buttons (crisp at any DPI)
- [ ] Dark mode / theme support
- [ ] GitHub Actions CI/CD pipeline building on windows-latest
- [ ] Nuitka compilation and executable packaging
- [ ] Code signing with an OV or EV certificate
- [ ] Inno Setup installer with file association and Start Menu shortcuts
- [ ] Auto-update mechanism (check GitHub Releases on startup)
- [ ] Diagnostic report export in Help menu
- [ ] Log rotation and cleanup
- [ ] Performance testing with 500+ page documents
- [ ] Final pass on the full test corpus

---

## 12. Key Risks and Mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| PyMuPDF AGPL licensing | Legal liability if distributing closed-source | Use pdfium-python (BSD) for rendering instead |
| Antivirus false positives on packaged .exe | Users unable to run the application | Use Nuitka instead of PyInstaller; always code-sign the executable |
| SmartScreen blocking unsigned executable | Users scared away on first launch | Obtain a code signing certificate (EV for instant trust) |
| Large PDF memory consumption | Application crashes or becomes unresponsive on big files | Lazy rendering + LRU cache + DPI tiers; test with 1000+ page documents |
| UI freezes during PDF operations | Poor user experience, appears broken | All PDF operations on background threads; never block the Qt main thread |
| Tesseract packaging complexity | OCR feature broken on some user machines | Bundle Tesseract binary and tessdata in the installer; test OCR in CI on Windows |
| pdfminer.six unmaintained | Future bugs with no upstream fixes available | Isolate behind a clean interface; be prepared to swap to a maintained fork |
| CJK font bundle size (~60 MB) | Installer too large for some users | Offer CJK as an optional downloadable language pack |
| Windows file locking conflicts | Cannot open or save files locked by other applications | Copy-to-temp fallback on open; atomic save via temp file + os.replace |
| Digital signature invalidation | Users unknowingly invalidate important signatures | Detect signatures on open; warn before any content-modifying save |

---

## 13. Conclusion

### Core Architectural Decisions

1. **pdfium-python for rendering** (not PyMuPDF) -- avoids the AGPL licensing risk while providing Chrome-grade PDF rendering quality with built-in font substitution.

2. **pikepdf for structural repair** -- backed by QPDF (C++), this is the most capable PDF repair library available in the Python ecosystem.

3. **Layered text extraction** -- four-tier fallback: pdfium (fast) then pdfminer.six (deep encoding access) then fonttools (glyph name mapping) then Tesseract OCR (last resort). Each tier catches cases the previous one cannot handle.

4. **Binary stream rescue** as the final fallback for catastrophically damaged PDFs -- direct byte-level scanning and decompression when even QPDF cannot parse the file structure.

5. **Everything off the main thread** -- rendering, repair, text extraction, OCR, and save operations all run on worker threads to keep the UI responsive at all times.

6. **Command-pattern undo/redo** -- designed into the architecture from Phase 1, not retrofitted later.

7. **Atomic file saves** -- write to temp then replace, never write directly to the source file.

8. **GitHub Actions on windows-latest** -- develop on macOS, build and test on real Windows in CI.

9. **Nuitka + code signing + Inno Setup** -- professional-grade Windows packaging that avoids SmartScreen warnings and antivirus false positives.

10. **Automated test corpus in CI** -- 50+ broken PDFs validated on every build to prevent regressions in the repair pipeline.

### What Makes This Approach Work

The key insight is that no single PDF library handles every failure mode. pikepdf excels at structural repair but does not render. pdfium excels at rendering and basic text extraction but cannot repair corrupt structures. pdfminer.six handles encoding edge cases that pdfium misses. Tesseract catches everything else by treating the page as an image. By layering these tools in a well-defined fallback chain, the application can handle a much wider range of broken PDFs than any single tool could alone.

The robustness dashboard makes this visible to the user -- they always know whether they are looking at original content, repaired content, or OCR-recovered content, which builds trust and sets appropriate expectations.

### Next Steps

1. Set up the Python project structure with PySide6 and pdfium-python.
2. Implement the basic viewer (Phase 1) to validate the tech stack.
3. Begin collecting broken PDF files for the test corpus.
4. Set up the GitHub Actions Windows build pipeline early -- do not defer this to Phase 5.
5. Make the licensing decision (open-source vs. commercial) before writing significant code.

---

## 14. Appendix A: Complete Licensing Audit

This appendix provides a comprehensive license audit for every library in the recommended stack, focused on whether each is safe for use in a **closed-source, commercially distributed Windows desktop application (.exe)**.

### 14.1 Per-Library Audit

#### pikepdf + QPDF

| Component | License |
|---|---|
| pikepdf (Python wrapper) | **MPL-2.0** (Mozilla Public License 2.0) |
| QPDF (C++ backend) | **Apache-2.0** |

MPL-2.0 is a weak, file-level copyleft. It does NOT infect your proprietary code. The copyleft obligation applies only to modifications you make to MPL-licensed source files themselves. You can statically link or bundle pikepdf into a larger proprietary work freely. If you modify pikepdf's own source files, you must make those modifications available under MPL-2.0. QPDF (Apache-2.0) has no copyleft at all.

**Safe for closed-source commercial distribution?** YES. Include both MPL-2.0 and Apache-2.0 license texts. If you modify pikepdf source files, share those modifications under MPL-2.0. You do NOT need to open-source your application.

#### pypdfium2 (pdfium-python) + PDFium

| Component | License |
|---|---|
| pypdfium2 (Python bindings) | **Apache-2.0 OR BSD-3-Clause** (dual-licensed, your choice) |
| PDFium (C++ backend, from Chromium) | **Apache-2.0 OR BSD-3-Clause** (dual-licensed, your choice) |

No copyleft whatsoever. PDFium was originally Foxit's commercial PDF SDK, open-sourced by Google for Chromium.

**Caveat:** Some binary builds may link against libgcc runtime, which could carry its own license terms. Verify the specific binary builds you distribute.

**Safe for closed-source commercial distribution?** YES. Include the license text and attribution notices. No source disclosure required.

#### PyMuPDF (fitz) + MuPDF -- DANGER

| Component | License |
|---|---|
| PyMuPDF (Python wrapper) | **AGPL-3.0** (open-source) or **Commercial** (from Artifex) |
| MuPDF (C backend) | **AGPL-3.0** (open-source) or **Commercial** (from Artifex) |

**This is the most dangerous license in the PDF ecosystem.** AGPL-3.0 is the strongest copyleft license in common use. If you distribute a .exe that links to or bundles MuPDF/PyMuPDF under AGPL, you must release your ENTIRE application's complete source code under AGPL-3.0. This applies to any form of linking -- static, dynamic, or bundled. There is no workaround.

**Safe for closed-source commercial distribution?** NO -- not under the AGPL. You must either (a) purchase a commercial license from Artifex (pricing is not public; reports range from $1,500 to $50,000+ depending on deployment), or (b) replace PyMuPDF with pypdfium2 as this plan recommends.

#### pdfminer.six

| Component | License |
|---|---|
| pdfminer.six | **MIT** |

Pure Python, no C/C++ backend. MIT is fully permissive. No copyleft.

**Safe for closed-source commercial distribution?** YES. Include the MIT license and copyright notice.

#### Tesseract OCR + pytesseract

| Component | License |
|---|---|
| Tesseract OCR (C++ engine) | **Apache-2.0** |
| pytesseract (Python wrapper) | **Apache-2.0** |

No copyleft. pytesseract is a thin wrapper that calls the Tesseract binary via subprocess (not linked), which further reduces any conceivable coupling concern. You must distribute the Tesseract .exe alongside your application or require the user to install it separately.

**Safe for closed-source commercial distribution?** YES. Include the Apache-2.0 license text and copyright notices.

#### PySide6 (Qt6) -- REQUIRES CAREFUL COMPLIANCE

| Component | License |
|---|---|
| PySide6 (Python bindings) | **LGPLv3** / GPLv2 / GPLv3 (or Commercial from Qt Company) |
| shiboken6 (binding generator) | **LGPLv3** / GPLv2 / GPLv3 (or Commercial) |
| Qt6 (C++ framework) | **LGPLv3** / GPLv2 / GPLv3 (or Commercial) |

**This is the second-most important license to get right.** LGPL v3 allows use in closed-source applications but imposes specific compliance obligations. Failure to meet these obligations triggers full GPL, which would require open-sourcing your entire application.

**LGPL v3 compliance requirements for .exe distribution:**

1. **Use onedir mode, NOT onefile.** You MUST use dynamic linking to PySide6/Qt6 libraries (DLLs). The user must be able to swap out the LGPL-licensed DLLs with modified versions. In onedir mode, PySide6 DLLs sit on disk and are replaceable. Onefile mode (which packs everything into a single .exe) is NOT LGPL-compliant because users cannot replace the bundled LGPL libraries.

2. **Provide PySide6/Qt6 source code access.** You must either include the complete corresponding source code for the LGPL-licensed libraries, or provide a written offer (valid for 3 years) to supply it on request. Pointing to the upstream Qt/PySide6 repository is generally acceptable.

3. **Include the LGPL and GPL license texts.** Distribute copies of both the LGPLv3 and GPLv3 license texts with your application.

4. **Display a prominent notice.** Show a prominent notice in your application's About dialog that it uses LGPL-licensed Qt libraries.

5. **Allow reverse engineering.** You CANNOT use technical measures (DRM, obfuscation of the linking interface) to prevent users from reverse-engineering the interface between your application and the LGPL libraries.

6. **Provide linking information.** Under LGPLv3 Section 4, you must provide sufficient information for a user to re-link your application with a modified version of the LGPL library. For Python applications distributed in onedir mode, this is inherently satisfied since Python modules remain importable and DLLs can be swapped on disk.

**Safe for closed-source commercial distribution?** YES, but ONLY if you follow all six requirements above. The simplest safe path is onedir distribution with DLLs exposed on disk.

#### fonttools

| Component | License |
|---|---|
| fonttools | **MIT** |

Pure Python (with optional Cython accelerators). MIT is fully permissive. No copyleft.

**Safe for closed-source commercial distribution?** YES. Include the MIT license and copyright notice.

#### Pillow

| Component | License |
|---|---|
| Pillow (Python library) | **MIT-CMU** (also known as HPND) |
| libjpeg / libjpeg-turbo (C dependency) | **IJG License** (permissive) / **Modified BSD-3-Clause** / **zlib License** |
| zlib (C dependency) | **zlib License** (permissive) |
| libpng (C dependency) | **libpng/zlib License** (permissive) |

No copyleft. Pillow and all its C dependencies use permissive licenses. The IJG license, zlib license, and BSD-3-Clause are all compatible with closed-source distribution.

**Safe for closed-source commercial distribution?** YES. Include all relevant license texts.

#### OpenCV (opencv-python)

| Component | License |
|---|---|
| OpenCV (C++ library, version 4.5.0+) | **Apache-2.0** |
| OpenCV (C++ library, version < 4.5.0) | **BSD-3-Clause** |
| opencv-python (Python wrapper) | **Apache-2.0** (current versions) |

No copyleft for the core library. **However:** The `opencv-contrib-python` package may contain algorithms with patent restrictions (e.g., SURF). Use `opencv-python` (not `opencv-contrib-python`) to avoid this. Some optional OpenCV dependencies may carry GPL licenses, but the pre-built pip package generally excludes these.

**Safe for closed-source commercial distribution?** YES (using `opencv-python`, NOT `opencv-contrib-python`). Include the Apache-2.0 license text. Avoid patented algorithms (SURF) unless you have a patent license.

#### Nuitka (as a build tool)

| Component | License |
|---|---|
| Nuitka (compiler, free version) | **AGPL-3.0 with runtime/binary exception** |
| Nuitka Commercial (paid) | Proprietary (subscription-based) |

Nuitka itself is AGPL-3.0, but the license explicitly grants an exception for compiled binaries, analogous to GCC's runtime exception. The .exe files you produce with Nuitka are NOT subject to AGPL requirements. You can build and distribute closed-source commercial binaries with the free version.

If you modify Nuitka's own source code and redistribute Nuitka itself, the AGPL applies to those modifications.

**Safe for building closed-source commercial .exe?** YES. The runtime exception explicitly permits this.

#### PyInstaller (as a build tool)

| Component | License |
|---|---|
| PyInstaller (builder scripts) | **GPL-2.0-or-later with Bootloader exception** |
| PyInstaller bootloader (embedded in .exe) | **GPL-2.0-or-later with Bootloader exception** |

The GPL exception explicitly allows using PyInstaller to build and distribute non-free (including commercial) programs. The bootloader code embedded in your .exe is covered by this exception. If you modify the bootloader source code itself, the modified bootloader must be released under GPL.

**Safe for building closed-source commercial .exe?** YES, as long as you do not modify the bootloader.

### 14.2 Alternative OCR Libraries

| Library | License | Size Impact | Notes |
|---|---|---|---|
| Tesseract + pytesseract | Apache-2.0 | ~15-30 MB per language | Mature, subprocess-based, 100+ languages. Recommended for small footprint. |
| EasyOCR | Apache-2.0 | ~2 GB (includes PyTorch) | Deep learning based, 80+ languages. Large dependency footprint. |
| PaddleOCR | Apache-2.0 | ~1.5 GB (includes PaddlePaddle) | High accuracy, 100+ languages. Large framework dependency. |
| RapidOCR | Apache-2.0 | ~80 MB (ONNX Runtime) | Uses PaddleOCR's models via ONNX Runtime -- no PaddlePaddle dependency. Best size/accuracy tradeoff. |
| docTR (Mindee) | Apache-2.0 | ~1-2 GB (PyTorch or TensorFlow) | Two-stage detection + recognition. |
| Surya OCR | **GPL-3.0** + restricted model weights | ~1 GB | NOT permissive. Requires commercial license for revenue > $2M. Avoid. |

**Recommendation for this project:** Start with **Tesseract** for its small footprint and maturity. If OCR accuracy becomes a priority, evaluate **RapidOCR** as an upgrade path -- it uses PaddleOCR's high-accuracy models but runs them via ONNX Runtime (~80 MB) instead of the full PaddlePaddle framework (~1.5 GB).

### 14.3 Other Libraries to Avoid

| Library | License | Why to Avoid |
|---|---|---|
| PyMuPDF / fitz | AGPL-3.0 | Requires open-sourcing entire application or commercial license |
| borb (PDF library) | AGPL-3.0 or Commercial | Same AGPL trap as PyMuPDF |
| Surya OCR | GPL-3.0 | Copyleft; also has revenue-based restrictions on model weights |
| ReportLab (some modules) | BSD (open-source) / Commercial (some features) | The open-source version is fine, but some advanced features require a commercial license |
| PyQt6 | GPL-3.0 or Commercial | Unlike PySide6 (LGPL), PyQt6's open-source license is full GPL -- no closed-source distribution allowed without a commercial license from Riverbank Computing |

### 14.4 Critical PySide6 vs PyQt6 Distinction

This deserves special emphasis because it is a common source of confusion:

- **PySide6** = LGPLv3 = CAN be used in closed-source commercial apps (with compliance steps)
- **PyQt6** = GPLv3 = CANNOT be used in closed-source commercial apps without buying a license from Riverbank Computing

These are both Python bindings for Qt6, and their APIs are nearly identical, but their licenses are fundamentally different. Always use **PySide6**, not PyQt6, for a closed-source commercial product.

### 14.5 Recommended License Compliance Checklist

Before distributing your .exe, verify all of the following:

- [ ] Application uses `onedir` packaging mode (not onefile) for LGPL compliance
- [ ] PySide6/Qt6 DLLs are on disk and swappable by the user
- [ ] An `About` dialog displays: "This application uses Qt6 (LGPLv3), pikepdf (MPL-2.0), and other open-source libraries"
- [ ] A `licenses/` directory is bundled with the application containing the full license text for every dependency
- [ ] A written offer for PySide6/Qt6 source code is included (or a URL to the upstream repository)
- [ ] No PyMuPDF, borb, Surya OCR, or PyQt6 code is linked or bundled
- [ ] `opencv-python` is used (not `opencv-contrib-python`)
- [ ] Tesseract binary is distributed as a separate .exe (subprocess invocation, not linked)
- [ ] No modifications were made to the PyInstaller bootloader (if using PyInstaller)
- [ ] Any modifications to pikepdf source files are documented and available under MPL-2.0

### 14.6 Summary Risk Table

| Library | License | Safe for Commercial .exe? | Key Obligation |
|---|---|---|---|
| pikepdf + QPDF | MPL-2.0 / Apache-2.0 | **YES** | Share modified pikepdf files under MPL-2.0 |
| pypdfium2 + PDFium | Apache-2.0 / BSD-3-Clause | **YES** | Attribution only |
| PyMuPDF + MuPDF | AGPL-3.0 | **NO** | Must open-source entire app, or buy commercial license |
| pdfminer.six | MIT | **YES** | Attribution only |
| Tesseract + pytesseract | Apache-2.0 | **YES** | Attribution only |
| PySide6 (Qt6) | LGPLv3 | **YES (with compliance)** | Onedir mode, swappable DLLs, prominent notice, source offer |
| fonttools | MIT | **YES** | Attribution only |
| Pillow | MIT-CMU | **YES** | Attribution only |
| OpenCV | Apache-2.0 | **YES** | Attribution; avoid patented contrib modules |
| Nuitka | AGPL-3.0 + binary exception | **YES (for output)** | Exception covers compiled binaries |
| PyInstaller | GPL-2.0 + bootloader exception | **YES** | Do not modify the bootloader |

**Bottom line:** The recommended stack in this plan is fully compatible with closed-source commercial distribution. The two items requiring the most care are (1) avoiding PyMuPDF entirely (use pypdfium2 instead) and (2) following the LGPL compliance steps for PySide6 (use onedir mode, include licenses, add About dialog notice).
