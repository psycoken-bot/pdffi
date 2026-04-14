from __future__ import annotations

import math
from enum import Enum, auto

from PySide6.QtCore import QPoint, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QGuiApplication, QImage, QPainter, QPen
from PySide6.QtWidgets import QAbstractScrollArea, QWidget

from src.document.document import Document
from src.viewer.page_cache import PageCache
from src.viewer.page_renderer import PageRendererPool

PAGE_GAP = 12  # pixels between pages
PAGE_SHADOW = 2


class ZoomMode(Enum):
    FIT_WIDTH = auto()
    FIT_PAGE = auto()
    CUSTOM = auto()


class PageView(QAbstractScrollArea):
    """Main viewport that displays PDF pages with continuous scrolling."""

    zoom_changed = Signal(float)  # current zoom percentage
    current_page_changed = Signal(int)  # 0-based page index

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._document: Document | None = None
        self._cache = PageCache(max_size=20)
        self._renderer: PageRendererPool | None = None

        self._zoom_mode = ZoomMode.FIT_WIDTH
        self._zoom_factor = 1.0  # scale relative to 72 DPI
        self._current_page = 0

        # Page layout info: list of (y_offset, width_px, height_px) for each page
        self._page_layouts: list[tuple[int, int, int]] = []
        self._total_height = 0

        # Search highlights: list of (page_index, x, y, w, h) in PDF points
        self._search_highlights: list[tuple[int, float, float, float, float]] = []
        self._current_highlight: int = -1  # index into _search_highlights

        # Text selection state
        self._selecting = False
        self._sel_start: QPoint | None = None
        self._sel_end: QPoint | None = None
        self._sel_page: int = -1
        self._sel_rects: list[tuple[int, float, float, float, float]] = []  # pdf-point rects

        self.viewport().setAutoFillBackground(True)
        palette = self.viewport().palette()
        palette.setColor(palette.ColorRole.Window, QColor(75, 75, 75))
        self.viewport().setPalette(palette)

        self.verticalScrollBar().valueChanged.connect(self._on_scroll)

    # -- public API --

    def set_document(self, document: Document) -> None:
        if self._renderer:
            self._renderer.clear_pending()
            self._renderer.wait_for_done(5000)
        self._document = document
        self._cache.clear()
        self._renderer = PageRendererPool(document, parent=self)
        self._renderer.page_rendered.connect(self._on_page_rendered)
        self._current_page = 0
        self._recalculate_layout()
        self.viewport().update()

    def clear_document(self) -> None:
        if self._renderer:
            self._renderer.clear_pending()
            self._renderer.wait_for_done(5000)  # wait for in-flight renders to finish
            self._renderer = None
        self._document = None
        self._cache.clear()
        self._page_layouts.clear()
        self._total_height = 0
        self._current_page = 0
        self.verticalScrollBar().setRange(0, 0)
        self.viewport().update()

    @property
    def zoom_mode(self) -> ZoomMode:
        return self._zoom_mode

    @property
    def zoom_percent(self) -> float:
        return self._zoom_factor * 100.0

    def set_zoom_fit_width(self) -> None:
        self._zoom_mode = ZoomMode.FIT_WIDTH
        self._recalculate_layout()
        self.viewport().update()

    def set_zoom_fit_page(self) -> None:
        self._zoom_mode = ZoomMode.FIT_PAGE
        self._recalculate_layout()
        self.viewport().update()

    def set_zoom_percent(self, percent: float) -> None:
        self._zoom_mode = ZoomMode.CUSTOM
        self._zoom_factor = max(0.1, min(percent / 100.0, 10.0))
        self._recalculate_layout()
        self.viewport().update()
        self.zoom_changed.emit(self._zoom_factor * 100.0)

    def zoom_in(self) -> None:
        self.set_zoom_percent(self.zoom_percent * 1.2)

    def zoom_out(self) -> None:
        self.set_zoom_percent(self.zoom_percent / 1.2)

    def go_to_page(self, page_index: int) -> None:
        if not self._document or not self._page_layouts:
            return
        page_index = max(0, min(page_index, self._document.page_count - 1))
        y_offset = self._page_layouts[page_index][0]
        self.verticalScrollBar().setValue(y_offset)

    @property
    def current_page(self) -> int:
        return self._current_page

    @property
    def page_count(self) -> int:
        return self._document.page_count if self._document else 0

    # -- search highlights --

    def set_search_highlights(self, highlights: list[tuple[int, float, float, float, float]]) -> None:
        """Set highlight rectangles. Each tuple is (page_index, x, y, w, h) in PDF points."""
        self._search_highlights = highlights
        self._current_highlight = 0 if highlights else -1
        self.viewport().update()

    def clear_search_highlights(self) -> None:
        self._search_highlights.clear()
        self._current_highlight = -1
        self.viewport().update()

    def set_current_highlight(self, index: int) -> None:
        if 0 <= index < len(self._search_highlights):
            self._current_highlight = index
            # Scroll to the highlighted match
            page_idx = self._search_highlights[index][0]
            self.go_to_page(page_idx)
            self.viewport().update()

    @property
    def highlight_count(self) -> int:
        return len(self._search_highlights)

    @property
    def current_highlight_index(self) -> int:
        return self._current_highlight

    # -- text selection --

    def get_selected_text(self) -> str:
        """Return currently selected text (placeholder for full implementation)."""
        # Full text selection requires mapping screen coords → PDF text positions,
        # which depends on the text extraction pipeline being wired in.
        # For now, return empty -- will be connected in MainWindow.
        return ""

    # -- layout calculation --

    def _recalculate_layout(self) -> None:
        if not self._document or self._document.page_count == 0:
            self._page_layouts.clear()
            self._total_height = 0
            self.verticalScrollBar().setRange(0, 0)
            return

        viewport_w = self.viewport().width()
        viewport_h = self.viewport().height()
        self._page_layouts.clear()
        y = PAGE_GAP

        for i in range(self._document.page_count):
            pw, ph = self._document.page_size(i)  # in points

            if self._zoom_mode == ZoomMode.FIT_WIDTH:
                usable_w = viewport_w - PAGE_GAP * 2 - PAGE_SHADOW * 2
                self._zoom_factor = usable_w / pw if pw > 0 else 1.0
            elif self._zoom_mode == ZoomMode.FIT_PAGE:
                usable_w = viewport_w - PAGE_GAP * 2 - PAGE_SHADOW * 2
                usable_h = viewport_h - PAGE_GAP * 2 - PAGE_SHADOW * 2
                scale_w = usable_w / pw if pw > 0 else 1.0
                scale_h = usable_h / ph if ph > 0 else 1.0
                self._zoom_factor = min(scale_w, scale_h)

            w_px = int(pw * self._zoom_factor)
            h_px = int(ph * self._zoom_factor)
            self._page_layouts.append((y, w_px, h_px))
            y += h_px + PAGE_GAP

        self._total_height = y
        self.verticalScrollBar().setRange(0, max(0, self._total_height - viewport_h))
        self.verticalScrollBar().setPageStep(viewport_h)
        self.zoom_changed.emit(self._zoom_factor * 100.0)

    # -- rendering --

    def _visible_pages(self) -> list[int]:
        """Return indices of pages visible in the viewport."""
        if not self._page_layouts:
            return []

        scroll_y = self.verticalScrollBar().value()
        vp_h = self.viewport().height()
        visible = []

        for i, (y_off, w_px, h_px) in enumerate(self._page_layouts):
            page_top = y_off - scroll_y
            page_bottom = page_top + h_px
            if page_bottom > 0 and page_top < vp_h:
                visible.append(i)

        return visible

    def _request_visible_renders(self) -> None:
        """Trigger renders for visible pages + 2 pages lookahead/lookbehind."""
        if not self._document or not self._renderer:
            return
        visible = self._visible_pages()
        if not visible:
            return

        buffer_pages = set()
        for idx in visible:
            buffer_pages.add(idx)
            for offset in range(1, 3):
                if idx - offset >= 0:
                    buffer_pages.add(idx - offset)
                if idx + offset < self._document.page_count:
                    buffer_pages.add(idx + offset)

        scale = round(self._zoom_factor, 4)
        for idx in buffer_pages:
            if self._cache.get(idx, scale) is None:
                self._renderer.request_render(idx, scale)

    def _on_page_rendered(self, page_index: int, scale: float, image: QImage) -> None:
        self._cache.put(page_index, scale, image)
        self.viewport().update()

    def _on_scroll(self) -> None:
        self._update_current_page()
        self._request_visible_renders()
        self.viewport().update()

    def _update_current_page(self) -> None:
        scroll_y = self.verticalScrollBar().value()
        vp_center = scroll_y + self.viewport().height() // 2

        for i, (y_off, w_px, h_px) in enumerate(self._page_layouts):
            if y_off <= vp_center <= y_off + h_px:
                if self._current_page != i:
                    self._current_page = i
                    self.current_page_changed.emit(i)
                return

    # -- Qt overrides --

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._recalculate_layout()
        self._request_visible_renders()

    def paintEvent(self, event) -> None:
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

        scroll_y = self.verticalScrollBar().value()
        vp_w = self.viewport().width()
        vp_h = self.viewport().height()
        scale = round(self._zoom_factor, 4)

        for i in self._visible_pages():
            y_off, w_px, h_px = self._page_layouts[i]
            x = (vp_w - w_px) // 2
            y = y_off - scroll_y

            # Draw shadow
            painter.fillRect(
                x + PAGE_SHADOW, y + PAGE_SHADOW,
                w_px + PAGE_SHADOW, h_px + PAGE_SHADOW,
                QColor(40, 40, 40, 120),
            )

            # Draw page background
            painter.fillRect(x, y, w_px, h_px, QColor(255, 255, 255))

            # Draw rendered content or placeholder
            cached = self._cache.get(i, scale)
            if cached is not None:
                painter.drawImage(QRect(x, y, w_px, h_px), cached)
            else:
                # Draw placeholder text
                painter.setPen(QPen(QColor(180, 180, 180)))
                painter.drawText(
                    QRect(x, y, w_px, h_px),
                    Qt.AlignmentFlag.AlignCenter,
                    f"Loading page {i + 1}...",
                )

            # Draw search highlights on this page
            self._paint_highlights(painter, i, x, y, w_px, h_px)

            # Draw thin border
            painter.setPen(QPen(QColor(180, 180, 180), 0.5))
            painter.drawRect(x, y, w_px - 1, h_px - 1)

        painter.end()

    def _paint_highlights(self, painter: QPainter, page_index: int, page_x: int, page_y: int, page_w: int, page_h: int) -> None:
        """Draw search match highlights for a given page."""
        if not self._search_highlights or not self._document:
            return

        pw, ph = self._document.page_size(page_index)
        if pw == 0 or ph == 0:
            return

        scale_x = page_w / pw
        scale_y = page_h / ph

        for idx, (pg, hx, hy, hw, hh) in enumerate(self._search_highlights):
            if pg != page_index:
                continue

            # Convert PDF points to screen pixels
            sx = page_x + int(hx * scale_x)
            sy = page_y + int(hy * scale_y)
            sw = max(int(hw * scale_x), 4)
            sh = max(int(hh * scale_y), 4)

            if idx == self._current_highlight:
                # Current match: orange
                painter.fillRect(sx, sy, sw, sh, QColor(255, 140, 0, 160))
                painter.setPen(QPen(QColor(255, 100, 0), 2))
                painter.drawRect(sx, sy, sw, sh)
            else:
                # Other matches: yellow
                painter.fillRect(sx, sy, sw, sh, QColor(255, 255, 0, 100))
                painter.setPen(QPen(QColor(200, 200, 0, 150), 1))
                painter.drawRect(sx, sy, sw, sh)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._recalculate_layout()
        self._request_visible_renders()

    def wheelEvent(self, event) -> None:
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            delta = event.angleDelta().y()
            if delta > 0:
                self.zoom_in()
            elif delta < 0:
                self.zoom_out()
            event.accept()
        else:
            super().wheelEvent(event)
