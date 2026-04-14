"""Per-page status tracking for the repair pipeline."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

import pypdfium2 as pdfium

from src.pipeline.repair import PageStatus

log = logging.getLogger("pdfeditor.pipeline")


@dataclass
class PageDiagnostic:
    """Detailed diagnostic info for a single page."""

    status: PageStatus = PageStatus.CLEAN
    issues: list[str] = field(default_factory=list)
    repair_steps: list[str] = field(default_factory=list)
    missing_fonts: list[str] = field(default_factory=list)


class PageStatusMap:
    """Tracks per-page repair status and diagnostics."""

    def __init__(self) -> None:
        self._pages: dict[int, PageDiagnostic] = {}

    def set_status(self, page_index: int, status: PageStatus) -> None:
        diag = self._get_or_create(page_index)
        diag.status = status

    def add_issue(self, page_index: int, issue: str) -> None:
        diag = self._get_or_create(page_index)
        diag.issues.append(issue)

    def add_repair_step(self, page_index: int, step: str) -> None:
        diag = self._get_or_create(page_index)
        diag.repair_steps.append(step)

    def add_missing_font(self, page_index: int, font_name: str) -> None:
        diag = self._get_or_create(page_index)
        diag.missing_fonts.append(font_name)

    def get(self, page_index: int) -> PageDiagnostic:
        return self._pages.get(page_index, PageDiagnostic())

    def get_status(self, page_index: int) -> PageStatus:
        return self._pages.get(page_index, PageDiagnostic()).status

    def all_statuses(self) -> dict[int, PageStatus]:
        return {i: d.status for i, d in self._pages.items()}

    @property
    def page_count(self) -> int:
        return len(self._pages)

    def clear(self) -> None:
        self._pages.clear()

    def _get_or_create(self, page_index: int) -> PageDiagnostic:
        if page_index not in self._pages:
            self._pages[page_index] = PageDiagnostic()
        return self._pages[page_index]

    def validate_pages(self, pdfium_doc: pdfium.PdfDocument, total_pages: int) -> None:
        """Validate each page by checking that pdfium can access it.

        Uses lightweight checks (page size) instead of rendering to avoid
        segfaults from concurrent pdfium access.
        """
        for i in range(total_pages):
            if i not in self._pages:
                self._pages[i] = PageDiagnostic()

            try:
                page = pdfium_doc[i]
                w, h = page.get_size()
                if w > 0 and h > 0:
                    log.info("Page %d: validation passed (%.0fx%.0f pt)", i, w, h)
                else:
                    self._pages[i].status = PageStatus.UNRECOVERABLE
                    self._pages[i].issues.append("Page has zero dimensions")
            except Exception as exc:
                log.error("Page %d validation failed: %s", i, exc)
                self._pages[i].status = PageStatus.UNRECOVERABLE
                self._pages[i].issues.append(f"Page access failed: {exc}")
