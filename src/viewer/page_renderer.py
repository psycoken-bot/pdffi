from __future__ import annotations

import logging
import threading

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal, Slot
from PySide6.QtGui import QImage

from src.document.document import Document

log = logging.getLogger("pdfeditor.render")

# pdfium is not thread-safe for concurrent renders from the same document.
# Serialize all render calls through a single lock.
_render_lock = threading.Lock()


class _RenderSignals(QObject):
    finished = Signal(int, float, QImage)  # page_index, scale, image
    error = Signal(int, str)  # page_index, error_message


class RenderTask(QRunnable):
    """Renders a single page on a thread pool worker."""

    def __init__(self, document: Document, page_index: int, scale: float) -> None:
        super().__init__()
        self.signals = _RenderSignals()
        self._document = document
        self._page_index = page_index
        self._scale = scale
        self.setAutoDelete(True)

    @Slot()
    def run(self) -> None:
        try:
            with _render_lock:
                bitmap = self._document.render_page(self._page_index, self._scale)
                pil_image = bitmap.to_pil()
            # Convert PIL Image -> QImage (can be done outside the lock)
            data = pil_image.tobytes("raw", "RGBA")
            qimage = QImage(
                data,
                pil_image.width,
                pil_image.height,
                pil_image.width * 4,
                QImage.Format.Format_RGBA8888,
            ).copy()  # .copy() to detach from the buffer
            log.info("Rendered page %d at scale %.2f (%dx%d)", self._page_index, self._scale, qimage.width(), qimage.height())
            self.signals.finished.emit(self._page_index, self._scale, qimage)
        except Exception as exc:
            log.error("Page %d render failed: %s", self._page_index, exc)
            self.signals.error.emit(self._page_index, str(exc))


class PageRendererPool(QObject):
    """Manages a pool of render workers."""

    page_rendered = Signal(int, float, QImage)  # page_index, scale, image
    render_error = Signal(int, str)

    def __init__(self, document: Document, max_workers: int = 1, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._document = document
        self._pool = QThreadPool()
        # pdfium is not thread-safe: only 1 concurrent render per document
        self._pool.setMaxThreadCount(1)
        self._pending: set[tuple[int, float]] = set()

    def request_render(self, page_index: int, scale: float) -> None:
        key = (page_index, round(scale, 4))
        if key in self._pending:
            return
        self._pending.add(key)
        task = RenderTask(self._document, page_index, scale)
        task.signals.finished.connect(self._on_finished)
        task.signals.error.connect(self._on_error)
        self._pool.start(task)

    def _on_finished(self, page_index: int, scale: float, image: QImage) -> None:
        key = (page_index, round(scale, 4))
        self._pending.discard(key)
        self.page_rendered.emit(page_index, scale, image)

    def _on_error(self, page_index: int, error_msg: str) -> None:
        self._pending = {k for k in self._pending if k[0] != page_index}
        self.render_error.emit(page_index, error_msg)

    def clear_pending(self) -> None:
        self._pool.clear()
        self._pending.clear()

    def wait_for_done(self, timeout_ms: int = -1) -> bool:
        return self._pool.waitForDone(timeout_ms)
