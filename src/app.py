from __future__ import annotations

import logging
import logging.handlers
import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from src.main_window import MainWindow
from src.viewer.themes import apply_theme, get_saved_theme

LOG_DIR = Path.home() / ".pdfeditor" / "logs"


def setup_logging() -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        handlers=[
            logging.handlers.RotatingFileHandler(
                LOG_DIR / "pdfeditor.log",
                maxBytes=5 * 1024 * 1024,
                backupCount=3,
                encoding="utf-8",
            ),
            logging.StreamHandler(),
        ],
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def run(args: list[str] | None = None) -> int:
    setup_logging()

    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )

    app = QApplication(args or sys.argv)
    app.setApplicationName("PDF Editor")
    app.setOrganizationName("PDFEditor")

    # Apply saved theme
    apply_theme(app, get_saved_theme())

    # Handle --smoke-test flag for CI
    cli_args = app.arguments()[1:]
    if "--smoke-test" in cli_args:
        window = MainWindow()
        window.show()
        logging.getLogger("pdfeditor").info("Smoke test passed")
        return 0

    window = MainWindow()
    window.show()

    # If a file path was passed as CLI argument, open it
    if cli_args:
        path = cli_args[0]
        if Path(path).is_file():
            window._load_document(path)

    return app.exec()
