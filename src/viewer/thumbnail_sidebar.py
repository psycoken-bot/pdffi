from __future__ import annotations

from PySide6.QtCore import QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QListWidget,
    QListWidgetItem,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QWidget,
)

from src.document.document import Document
from src.viewer.page_cache import PageCache
from src.viewer.page_renderer import PageRendererPool

THUMB_WIDTH = 150
THUMB_MARGIN = 8


class ThumbnailDelegate(QStyledItemDelegate):
    """Custom delegate to draw thumbnail items with page number labels."""

    def __init__(self, sidebar: ThumbnailSidebar) -> None:
        super().__init__(sidebar)
        self._sidebar = sidebar

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        page_index = index.row()
        rect = option.rect

        # Selection highlight
        if option.state & QStyleOptionViewItem.StateFlag.State_Selected:
            painter.fillRect(rect, QColor(51, 153, 255, 80))

        # Get cached thumbnail
        image = self._sidebar.get_thumbnail(page_index)
        if image is not None:
            # Center the image in the item rect
            img_w = image.width()
            img_h = image.height()
            x = rect.x() + (rect.width() - img_w) // 2
            y = rect.y() + THUMB_MARGIN
            painter.drawImage(x, y, image)
        else:
            # Placeholder
            x = rect.x() + THUMB_MARGIN
            y = rect.y() + THUMB_MARGIN
            w = rect.width() - THUMB_MARGIN * 2
            h = rect.height() - THUMB_MARGIN * 2 - 16
            painter.fillRect(x, y, w, h, QColor(220, 220, 220))
            painter.setPen(QPen(QColor(150, 150, 150)))
            painter.drawText(QRect(x, y, w, h), Qt.AlignmentFlag.AlignCenter, "...")

        # Page number label
        label_rect = QRect(rect.x(), rect.bottom() - 18, rect.width(), 16)
        painter.setPen(QPen(QColor(200, 200, 200)))
        painter.drawText(label_rect, Qt.AlignmentFlag.AlignCenter, str(page_index + 1))

    def sizeHint(self, option: QStyleOptionViewItem, index) -> QSize:
        page_index = index.row()
        doc = self._sidebar._document
        if doc and doc.is_open and page_index < doc.page_count:
            pw, ph = doc.page_size(page_index)
            usable_w = THUMB_WIDTH - THUMB_MARGIN * 2
            scale = usable_w / pw if pw > 0 else 1.0
            h = int(ph * scale) + THUMB_MARGIN * 2 + 20  # +20 for label
            return QSize(THUMB_WIDTH, h)
        return QSize(THUMB_WIDTH, 200)


class ThumbnailSidebar(QListWidget):
    """Sidebar showing page thumbnails."""

    page_clicked = Signal(int)  # 0-based page index

    THUMB_DPI_SCALE = 72 / 72  # We'll compute actual scale per page

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._document: Document | None = None
        self._cache = PageCache(max_size=50)
        self._renderer: PageRendererPool | None = None

        self.setFixedWidth(THUMB_WIDTH + 20)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setItemDelegate(ThumbnailDelegate(self))

        palette = self.palette()
        palette.setColor(palette.ColorRole.Base, QColor(60, 60, 60))
        self.setPalette(palette)

        self.currentRowChanged.connect(self._on_row_changed)

    def set_document(self, document: Document) -> None:
        if self._renderer:
            self._renderer.clear_pending()
            self._renderer.wait_for_done(5000)
        self._document = document
        self._cache.clear()
        self._renderer = PageRendererPool(document, max_workers=1, parent=self)
        self._renderer.page_rendered.connect(self._on_thumb_rendered)
        self._populate()

    def clear_document(self) -> None:
        if self._renderer:
            self._renderer.clear_pending()
            self._renderer.wait_for_done(5000)
            self._renderer = None
        self._document = None
        self._cache.clear()
        self.clear()

    def _populate(self) -> None:
        self.clear()
        if not self._document:
            return
        for i in range(self._document.page_count):
            item = QListWidgetItem()
            self.addItem(item)
        # Request thumbnails for initial visible items
        self._request_visible_thumbnails()

    def _request_visible_thumbnails(self) -> None:
        if not self._document or not self._renderer:
            return
        for i in range(self._document.page_count):
            item = self.item(i)
            if item is None:
                continue
            item_rect = self.visualItemRect(item)
            if item_rect.intersects(self.viewport().rect()):
                pw, ph = self._document.page_size(i)
                usable_w = THUMB_WIDTH - THUMB_MARGIN * 2
                scale = usable_w / pw if pw > 0 else 1.0
                thumb_scale = round(scale, 4)
                if self._cache.get(i, thumb_scale) is None:
                    self._renderer.request_render(i, thumb_scale)

    def _on_thumb_rendered(self, page_index: int, scale: float, image: QImage) -> None:
        self._cache.put(page_index, scale, image)
        self.viewport().update()

    def get_thumbnail(self, page_index: int) -> QImage | None:
        if not self._document:
            return None
        pw, ph = self._document.page_size(page_index)
        usable_w = THUMB_WIDTH - THUMB_MARGIN * 2
        scale = round(usable_w / pw if pw > 0 else 1.0, 4)
        return self._cache.get(page_index, scale)

    def set_current_page(self, page_index: int) -> None:
        self.blockSignals(True)
        self.setCurrentRow(page_index)
        self.blockSignals(False)

    def _on_row_changed(self, row: int) -> None:
        if row >= 0:
            self.page_clicked.emit(row)

    def scrollContentsBy(self, dx: int, dy: int) -> None:
        super().scrollContentsBy(dx, dy)
        self._request_visible_thumbnails()
