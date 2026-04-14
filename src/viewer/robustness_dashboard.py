"""Robustness Dashboard - shows per-page health indicators."""
from __future__ import annotations

from PySide6.QtCore import QRect, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from src.pipeline.page_status import PageDiagnostic, PageStatusMap
from src.pipeline.repair import PageStatus

STATUS_COLORS = {
    PageStatus.CLEAN: QColor(76, 175, 80),        # green
    PageStatus.REPAIRED: QColor(255, 235, 59),     # yellow
    PageStatus.IMAGE_RESCUE: QColor(255, 152, 0),  # orange
    PageStatus.OCR: QColor(255, 152, 0),           # orange
    PageStatus.UNRECOVERABLE: QColor(244, 67, 54), # red
}

STATUS_LABELS = {
    PageStatus.CLEAN: "Clean",
    PageStatus.REPAIRED: "Repaired",
    PageStatus.IMAGE_RESCUE: "Image Rescue",
    PageStatus.OCR: "OCR Recovery",
    PageStatus.UNRECOVERABLE: "Unrecoverable",
}


class PageHealthBadge(QWidget):
    """Small clickable badge showing a page's health status."""

    clicked = Signal(int)  # page_index

    def __init__(self, page_index: int, status: PageStatus, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._page_index = page_index
        self._status = status
        self.setFixedSize(24, 24)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(f"Page {page_index + 1}: {STATUS_LABELS[status]}")

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = STATUS_COLORS[self._status]
        painter.setBrush(color)
        painter.setPen(QPen(color.darker(130), 1))
        painter.drawEllipse(2, 2, 20, 20)

        # Draw page number
        painter.setPen(QPen(QColor(0, 0, 0)))
        font = painter.font()
        font.setPixelSize(9)
        painter.setFont(font)
        painter.drawText(QRect(2, 2, 20, 20), Qt.AlignmentFlag.AlignCenter, str(self._page_index + 1))
        painter.end()

    def mousePressEvent(self, event) -> None:
        self.clicked.emit(self._page_index)


class PageDetailDialog(QDialog):
    """Shows detailed diagnostic info for a page."""

    def __init__(self, page_index: int, diag: PageDiagnostic, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Page {page_index + 1} - Diagnostic Details")
        self.setMinimumSize(400, 300)

        layout = QVBoxLayout(self)

        # Status header
        color = STATUS_COLORS[diag.status]
        header = QLabel(f"Status: {STATUS_LABELS[diag.status]}")
        header.setStyleSheet(f"font-weight: bold; color: {color.name()}; font-size: 14px;")
        layout.addWidget(header)

        # Details
        details = QTextEdit()
        details.setReadOnly(True)

        text_parts = []
        if diag.issues:
            text_parts.append("Issues detected:")
            for issue in diag.issues:
                text_parts.append(f"  - {issue}")
            text_parts.append("")

        if diag.repair_steps:
            text_parts.append("Repair steps taken:")
            for step in diag.repair_steps:
                text_parts.append(f"  - {step}")
            text_parts.append("")

        if diag.missing_fonts:
            text_parts.append("Missing fonts:")
            for font in diag.missing_fonts:
                text_parts.append(f"  - {font}")
            text_parts.append("")

        if not text_parts:
            text_parts.append("No issues detected. Page rendered cleanly from original source.")

        details.setPlainText("\n".join(text_parts))
        layout.addWidget(details)


class RobustnessDashboard(QWidget):
    """Collapsible panel showing per-page document health."""

    page_clicked = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._status_map: PageStatusMap | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)

        # Legend
        legend_layout = QHBoxLayout()
        for status, label in STATUS_LABELS.items():
            color = STATUS_COLORS[status]
            dot = QLabel(f"<span style='color:{color.name()};'>●</span> {label}")
            dot.setStyleSheet("font-size: 11px;")
            legend_layout.addWidget(dot)
        legend_layout.addStretch()
        layout.addLayout(legend_layout)

        # Scroll area for badges
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setMaximumHeight(60)
        self._badge_container = QWidget()
        self._badge_layout = QHBoxLayout(self._badge_container)
        self._badge_layout.setContentsMargins(2, 2, 2, 2)
        self._badge_layout.setSpacing(3)
        self._scroll.setWidget(self._badge_container)
        layout.addWidget(self._scroll)

        # Summary label
        self._summary = QLabel("")
        self._summary.setStyleSheet("font-size: 11px; color: #aaa;")
        layout.addWidget(self._summary)

    def set_status_map(self, status_map: PageStatusMap) -> None:
        self._status_map = status_map
        self._rebuild_badges()

    def clear(self) -> None:
        self._status_map = None
        self._clear_badges()
        self._summary.setText("")

    def _clear_badges(self) -> None:
        while self._badge_layout.count():
            item = self._badge_layout.takeAt(0)
            widget = item.widget()
            if widget:
                widget.deleteLater()

    def _rebuild_badges(self) -> None:
        self._clear_badges()
        if not self._status_map:
            return

        statuses = self._status_map.all_statuses()
        counts = {s: 0 for s in PageStatus}

        for page_index in sorted(statuses.keys()):
            status = statuses[page_index]
            counts[status] += 1
            badge = PageHealthBadge(page_index, status)
            badge.clicked.connect(self._on_badge_clicked)
            self._badge_layout.addWidget(badge)

        self._badge_layout.addStretch()

        # Summary
        total = len(statuses)
        parts = []
        for status, count in counts.items():
            if count > 0:
                parts.append(f"{count} {STATUS_LABELS[status].lower()}")
        self._summary.setText(f"{total} pages: " + ", ".join(parts))

    def _on_badge_clicked(self, page_index: int) -> None:
        if self._status_map:
            diag = self._status_map.get(page_index)
            dlg = PageDetailDialog(page_index, diag, self)
            dlg.exec()
        self.page_clicked.emit(page_index)
