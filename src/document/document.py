from __future__ import annotations

import io
import logging
import tempfile
from pathlib import Path

import pikepdf
import pypdfium2 as pdfium
from PySide6.QtCore import QObject, Signal

from src.pipeline.fonts import audit_document_fonts
from src.pipeline.page_status import PageStatusMap
from src.pipeline.repair import PageStatus, RepairPipeline, RepairResult

log = logging.getLogger("pdfeditor.document")


class Document(QObject):
    """Wraps a pdfium document handle with pikepdf repair pipeline."""

    loaded = Signal()
    closed = Signal()
    password_needed = Signal(str)  # filename

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._pdf: pdfium.PdfDocument | None = None
        self._pikepdf: pikepdf.Pdf | None = None
        self._path: Path | None = None
        self._page_rotations: dict[int, int] = {}
        self._repair_pipeline = RepairPipeline()
        self._repair_result: RepairResult | None = None
        self._page_status_map = PageStatusMap()
        self._temp_path: Path | None = None  # for repaired files

    # -- lifecycle --

    def open(self, path: str | Path, password: str = "") -> None:
        self.close()
        path = Path(path)
        log.info("Opening %s (%.1f MB)", path.name, path.stat().st_size / 1e6)

        # Step 1: Check encryption
        is_encrypted, needs_password = self._repair_pipeline.check_encryption(path)
        if needs_password and not password:
            self._path = path
            self.password_needed.emit(path.name)
            return

        # Step 2: Run repair pipeline with pikepdf
        result = self._repair_pipeline.open(path, password=password)
        self._repair_result = result

        if not result.success:
            raise RuntimeError(
                f"Failed to open PDF: {'; '.join(result.warnings) or 'unknown error'}"
            )

        self._pikepdf = result.pdf
        self._path = path

        # Step 3: If repair was needed, save to temp file for pdfium to open
        if result.repair_method != "recover" or result.repair_method == "binary_rescue":
            self._temp_path = Path(tempfile.mktemp(suffix=".pdf"))
            result.pdf.save(str(self._temp_path))
            self._pdf = pdfium.PdfDocument(str(self._temp_path))
            log.info("Opened repaired copy via %s", result.repair_method)
        else:
            # Normal open - pdfium opens the original file
            try:
                if password:
                    self._pdf = pdfium.PdfDocument(str(path), password=password)
                else:
                    self._pdf = pdfium.PdfDocument(str(path))
            except Exception:
                # Fallback: save pikepdf's repaired version for pdfium
                self._temp_path = Path(tempfile.mktemp(suffix=".pdf"))
                result.pdf.save(str(self._temp_path))
                self._pdf = pdfium.PdfDocument(str(self._temp_path))

        self._page_rotations.clear()

        # Step 4: Validate pages and build status map
        self._page_status_map.clear()
        n_pages = len(self._pdf)

        # Mark pages based on repair method
        for i in range(n_pages):
            if result.repair_method == "recover":
                self._page_status_map.set_status(i, PageStatus.CLEAN)
            elif result.repair_method in ("ignore_xref_streams", "eof_scan"):
                self._page_status_map.set_status(i, PageStatus.REPAIRED)
                self._page_status_map.add_repair_step(i, f"Repaired via {result.repair_method}")
            elif result.repair_method == "binary_rescue":
                self._page_status_map.set_status(i, PageStatus.IMAGE_RESCUE)
                self._page_status_map.add_repair_step(i, "Recovered from raw binary streams")

        # Step 5: Validate each page renders correctly
        self._page_status_map.validate_pages(self._pdf, n_pages)

        # Step 6: Audit fonts
        if self._pikepdf:
            font_audit = audit_document_fonts(self._pikepdf)
            for page_idx, fonts in font_audit.items():
                for font in fonts:
                    if font.needs_substitution:
                        self._page_status_map.add_missing_font(page_idx, font.name)
                        if self._page_status_map.get_status(page_idx) == PageStatus.CLEAN:
                            self._page_status_map.set_status(page_idx, PageStatus.REPAIRED)
                            self._page_status_map.add_issue(
                                page_idx,
                                f"Font '{font.name}' not embedded, using '{font.substitute}'"
                            )

        for warning in result.warnings:
            log.warning(warning)

        log.info(
            "Opened successfully: %d pages (repair=%s)",
            self.page_count,
            result.repair_method,
        )
        self.loaded.emit()

    def close(self) -> None:
        if self._pdf is not None:
            self._pdf.close()
            self._pdf = None
        if self._pikepdf is not None:
            self._pikepdf.close()
            self._pikepdf = None
        if self._temp_path and self._temp_path.exists():
            try:
                self._temp_path.unlink()
            except Exception:
                pass
            self._temp_path = None
        self._path = None
        self._page_rotations.clear()
        self._repair_result = None
        self._page_status_map.clear()
        self.closed.emit()

    @property
    def is_open(self) -> bool:
        return self._pdf is not None

    @property
    def path(self) -> Path | None:
        return self._path

    @property
    def page_count(self) -> int:
        if self._pdf is None:
            return 0
        return len(self._pdf)

    @property
    def repair_result(self) -> RepairResult | None:
        return self._repair_result

    @property
    def page_status_map(self) -> PageStatusMap:
        return self._page_status_map

    # -- page info --

    def page_size(self, index: int) -> tuple[float, float]:
        page = self._pdf[index]
        w, h = page.get_size()
        rotation = self._page_rotations.get(index, 0)
        if rotation in (90, 270):
            w, h = h, w
        return (w, h)

    def get_rotation(self, index: int) -> int:
        return self._page_rotations.get(index, 0)

    def set_rotation(self, index: int, degrees: int) -> None:
        degrees = degrees % 360
        self._page_rotations[index] = degrees

    # -- rendering --

    def render_page(self, index: int, scale: float = 1.0) -> pdfium.PdfBitmap:
        page = self._pdf[index]
        rotation = self._page_rotations.get(index, 0)
        bitmap = page.render(
            scale=scale,
            rotation=rotation // 90,
        )
        return bitmap

    @property
    def pdf(self) -> pdfium.PdfDocument | None:
        return self._pdf
