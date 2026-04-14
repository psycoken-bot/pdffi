"""Dark mode / theme support."""
from __future__ import annotations

from PySide6.QtCore import QSettings
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

SETTINGS_KEY = "appearance/theme"


def apply_theme(app: QApplication, theme: str = "system") -> None:
    """Apply a theme to the application. Options: 'light', 'dark', 'system'."""
    if theme == "dark":
        _apply_dark_palette(app)
    elif theme == "light":
        _apply_light_palette(app)
    else:
        # System default -- reset to default palette
        app.setPalette(app.style().standardPalette())


def get_saved_theme() -> str:
    settings = QSettings("PDFEditor", "PDFEditor")
    return settings.value(SETTINGS_KEY, "system")


def save_theme(theme: str) -> None:
    settings = QSettings("PDFEditor", "PDFEditor")
    settings.setValue(SETTINGS_KEY, theme)


def _apply_dark_palette(app: QApplication) -> None:
    palette = QPalette()

    # Window
    palette.setColor(QPalette.ColorRole.Window, QColor(45, 45, 45))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(220, 220, 220))

    # Base (input fields, list backgrounds)
    palette.setColor(QPalette.ColorRole.Base, QColor(35, 35, 35))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor(50, 50, 50))

    # Text
    palette.setColor(QPalette.ColorRole.Text, QColor(220, 220, 220))
    palette.setColor(QPalette.ColorRole.BrightText, QColor(255, 255, 255))

    # Buttons
    palette.setColor(QPalette.ColorRole.Button, QColor(55, 55, 55))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor(220, 220, 220))

    # Highlights
    palette.setColor(QPalette.ColorRole.Highlight, QColor(51, 133, 255))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor(255, 255, 255))

    # Tooltips
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor(60, 60, 60))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor(220, 220, 220))

    # Links
    palette.setColor(QPalette.ColorRole.Link, QColor(100, 160, 255))
    palette.setColor(QPalette.ColorRole.LinkVisited, QColor(150, 120, 255))

    # Disabled
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, QColor(120, 120, 120))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, QColor(120, 120, 120))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, QColor(120, 120, 120))

    app.setPalette(palette)
    app.setStyleSheet(
        "QToolTip { color: #ddd; background: #3c3c3c; border: 1px solid #555; }"
    )


def _apply_light_palette(app: QApplication) -> None:
    app.setPalette(app.style().standardPalette())
    app.setStyleSheet("")
