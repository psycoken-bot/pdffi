"""Print support using QPrinter and QPrintDialog."""
from __future__ import annotations

import logging

from PySide6.QtCore import QMarginsF, QRectF, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtPrintSupport import QPrintDialog, QPrintPreviewDialog, QPrinter
from PySide6.QtWidgets import QWidget

from src.document.document import Document
from src.viewer.page_renderer import _render_lock

log = logging.getLogger("pdfeditor.print")


def print_document(document: Document, parent: QWidget | None = None) -> None:
    """Open a print dialog and print the document."""
    if not document.is_open:
        return

    printer = QPrinter(QPrinter.PrinterMode.HighResolution)
    printer.setDocName(document.path.stem if document.path else "PDF Document")

    dialog = QPrintDialog(printer, parent)
    dialog.setMinMax(1, document.page_count)
    dialog.setOption(QPrintDialog.PrintDialogOption.PrintPageRange)

    if dialog.exec() != QPrintDialog.DialogCode.Accepted:
        return

    _render_to_printer(document, printer)


def print_preview(document: Document, parent: QWidget | None = None) -> None:
    """Open a print preview dialog."""
    if not document.is_open:
        return

    printer = QPrinter(QPrinter.PrinterMode.HighResolution)
    printer.setDocName(document.path.stem if document.path else "PDF Document")

    preview = QPrintPreviewDialog(printer, parent)
    preview.paintRequested.connect(lambda p: _render_to_printer(document, p))
    preview.exec()


def _render_to_printer(document: Document, printer: QPrinter) -> None:
    """Render document pages to the printer."""
    painter = QPainter()
    if not painter.begin(printer):
        log.error("Failed to begin painting to printer")
        return

    # Determine page range
    from_page = printer.fromPage()
    to_page = printer.toPage()
    if from_page == 0 and to_page == 0:
        from_page = 1
        to_page = document.page_count
    else:
        to_page = min(to_page, document.page_count)

    printer_dpi = printer.resolution()
    page_rect = printer.pageRect(QPrinter.Unit.Point)

    for page_num in range(from_page, to_page + 1):
        if page_num > from_page:
            printer.newPage()

        page_index = page_num - 1
        pw, ph = document.page_size(page_index)

        # Calculate scale to fit the page onto the printable area
        scale_x = page_rect.width() / pw if pw > 0 else 1.0
        scale_y = page_rect.height() / ph if ph > 0 else 1.0
        scale = min(scale_x, scale_y)

        # Render at printer DPI
        render_scale = (printer_dpi / 72.0)
        with _render_lock:
            bitmap = document.render_page(page_index, scale=render_scale)
            pil_image = bitmap.to_pil()

        data = pil_image.tobytes("raw", "RGBA")
        qimage = QImage(
            data, pil_image.width, pil_image.height,
            pil_image.width * 4, QImage.Format.Format_RGBA8888,
        ).copy()

        # Draw centered on the page
        target_w = pw * scale
        target_h = ph * scale
        x_offset = (page_rect.width() - target_w) / 2
        y_offset = (page_rect.height() - target_h) / 2

        target_rect = QRectF(x_offset, y_offset, target_w, target_h)
        source_rect = QRectF(0, 0, qimage.width(), qimage.height())
        painter.drawImage(target_rect, qimage, source_rect)

        log.info("Printed page %d/%d", page_num, to_page)

    painter.end()
