"""In-document search bar (Ctrl+F)."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QWidget,
)


class SearchBar(QWidget):
    """Search bar that appears at the top of the viewport."""

    search_requested = Signal(str, bool, bool)  # query, case_sensitive, whole_word
    next_match = Signal()
    prev_match = Signal()
    closed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setVisible(False)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 4)
        layout.setSpacing(6)

        self._input = QLineEdit()
        self._input.setPlaceholderText("Find in document...")
        self._input.setMinimumWidth(200)
        self._input.returnPressed.connect(self._on_search)
        layout.addWidget(self._input)

        self._case_check = QCheckBox("Aa")
        self._case_check.setToolTip("Case sensitive")
        layout.addWidget(self._case_check)

        self._word_check = QCheckBox("W")
        self._word_check.setToolTip("Whole word")
        layout.addWidget(self._word_check)

        prev_btn = QPushButton("< Prev")
        prev_btn.setFixedWidth(60)
        prev_btn.clicked.connect(self.prev_match.emit)
        layout.addWidget(prev_btn)

        next_btn = QPushButton("Next >")
        next_btn.setFixedWidth(60)
        next_btn.clicked.connect(self.next_match.emit)
        layout.addWidget(next_btn)

        self._match_label = QLabel("")
        self._match_label.setMinimumWidth(80)
        layout.addWidget(self._match_label)

        close_btn = QPushButton("x")
        close_btn.setFixedWidth(24)
        close_btn.setFlat(True)
        close_btn.clicked.connect(self._close)
        layout.addWidget(close_btn)

        layout.addStretch()

        self.setStyleSheet(
            "SearchBar { background: #2d2d2d; border-bottom: 1px solid #555; }"
            "QLineEdit { background: #3d3d3d; color: #eee; border: 1px solid #555; padding: 3px; }"
            "QPushButton { color: #ccc; }"
            "QCheckBox { color: #ccc; }"
            "QLabel { color: #aaa; }"
        )

    def activate(self) -> None:
        self.setVisible(True)
        self._input.setFocus()
        self._input.selectAll()

    def _close(self) -> None:
        self.setVisible(False)
        self.closed.emit()

    def _on_search(self) -> None:
        query = self._input.text()
        if query:
            self.search_requested.emit(
                query,
                self._case_check.isChecked(),
                self._word_check.isChecked(),
            )

    def set_match_info(self, current: int, total: int) -> None:
        if total == 0:
            self._match_label.setText("No matches")
        else:
            self._match_label.setText(f"{current + 1} of {total}")

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self._close()
        elif event.key() == Qt.Key.Key_Return and event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self.prev_match.emit()
        elif event.key() == Qt.Key.Key_F3:
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                self.prev_match.emit()
            else:
                self.next_match.emit()
        else:
            super().keyPressEvent(event)
