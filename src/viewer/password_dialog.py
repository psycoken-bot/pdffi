"""Password prompt dialog for encrypted PDFs."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLabel,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)


class PasswordDialog(QDialog):
    """Prompts the user for a PDF password, up to max_attempts times."""

    def __init__(
        self,
        filename: str,
        attempt: int = 1,
        max_attempts: int = 3,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Password Required")
        self.setMinimumWidth(350)

        layout = QVBoxLayout(self)

        if attempt > 1:
            warning = QLabel(f"Incorrect password. Attempt {attempt} of {max_attempts}.")
            warning.setStyleSheet("color: #cc3333; font-weight: bold;")
            layout.addWidget(warning)

        label = QLabel(f"The file <b>{filename}</b> is encrypted.\nPlease enter the password:")
        label.setWordWrap(True)
        layout.addWidget(label)

        self._password_input = QLineEdit()
        self._password_input.setEchoMode(QLineEdit.EchoMode.Password)
        self._password_input.setPlaceholderText("Enter password...")
        layout.addWidget(self._password_input)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._password_input.setFocus()

    @property
    def password(self) -> str:
        return self._password_input.text()
