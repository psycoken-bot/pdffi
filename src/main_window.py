from __future__ import annotations

import json
import logging
from pathlib import Path

from PySide6.QtCore import QSettings, QSize, Qt
from PySide6.QtGui import QAction, QGuiApplication, QIcon, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenuBar,
    QMessageBox,
    QSpinBox,
    QSplitter,
    QStatusBar,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from src.commands.edit_history import EditHistory
from src.document.document import Document
from src.editing.annotations import AnnotationData, AnnotationType, Color
from src.editing.edit_commands import (
    AddAnnotationCommand,
    DeletePageCommand,
    DuplicatePageCommand,
    ExtractPagesCommand,
    InsertPagesFromFileCommand,
    MovePageCommand,
    RotatePageCommand,
)
from src.editing.forms import detect_form_fields
from src.editing.save import create_backup, has_digital_signatures, save_as, save_full, save_incremental
from src.pipeline.text_extract import TextExtractionPipeline
from src.updater import APP_VERSION, UpdateInfo, check_for_updates
from src.viewer.diagnostics import export_diagnostic_report
from src.viewer.page_view import PageView, ZoomMode
from src.viewer.password_dialog import PasswordDialog
from src.viewer.print_support import print_document, print_preview
from src.viewer.robustness_dashboard import RobustnessDashboard
from src.viewer.search_bar import SearchBar
from src.viewer.themes import apply_theme, get_saved_theme, save_theme
from src.viewer.thumbnail_sidebar import ThumbnailSidebar

log = logging.getLogger("pdfeditor.ui")

MAX_RECENT_FILES = 10
SETTINGS_ORG = "PDFEditor"
SETTINGS_APP = "PDFEditor"


class GoToPageDialog(QDialog):
    def __init__(self, current: int, total: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Go to Page")
        layout = QVBoxLayout(self)
        label = QLabel(f"Page number (1 - {total}):")
        layout.addWidget(label)
        self.spin = QSpinBox()
        self.spin.setRange(1, total)
        self.spin.setValue(current + 1)
        self.spin.selectAll()
        layout.addWidget(self.spin)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("PDF Editor")
        self.setMinimumSize(900, 600)
        self.resize(1200, 800)

        self._document = Document(parent=self)
        self._history = EditHistory(parent=self)
        self._settings = QSettings(SETTINGS_ORG, SETTINGS_APP)
        self._text_pipeline: TextExtractionPipeline | None = None
        self._search_matches: list = []
        self._current_match: int = -1
        self._has_page_changes = False  # tracks whether full save is needed

        self._setup_ui()
        self._setup_menus()
        self._setup_toolbar()
        self._setup_statusbar()
        self._connect_signals()

    # -- UI setup --

    def _setup_ui(self) -> None:
        central = QWidget()
        main_layout = QVBoxLayout(central)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        # Search bar (hidden by default)
        self._search_bar = SearchBar()
        main_layout.addWidget(self._search_bar)

        splitter = QSplitter(Qt.Orientation.Horizontal)

        self._thumbnail_sidebar = ThumbnailSidebar()
        splitter.addWidget(self._thumbnail_sidebar)

        self._page_view = PageView()
        splitter.addWidget(self._page_view)

        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([170, 1030])

        main_layout.addWidget(splitter, 1)

        # Robustness Dashboard (bottom panel, hidden by default)
        self._dashboard = RobustnessDashboard()
        self._dashboard.setVisible(False)
        self._dashboard.page_clicked.connect(self._page_view.go_to_page)
        main_layout.addWidget(self._dashboard)

        self.setCentralWidget(central)

    def _setup_menus(self) -> None:
        menubar = self.menuBar()

        # -- File menu --
        file_menu = menubar.addMenu("&File")

        self._open_action = QAction("&Open...", self)
        self._open_action.setShortcut(QKeySequence.StandardKey.Open)
        self._open_action.triggered.connect(self._open_file)
        file_menu.addAction(self._open_action)

        self._recent_menu = file_menu.addMenu("Open &Recent")
        self._update_recent_menu()

        file_menu.addSeparator()

        self._save_action = QAction("&Save", self)
        self._save_action.setShortcut(QKeySequence.StandardKey.Save)
        self._save_action.triggered.connect(self._save_document)
        self._save_action.setEnabled(False)
        file_menu.addAction(self._save_action)

        save_as_action = QAction("Save &As...", self)
        save_as_action.setShortcut(QKeySequence("Ctrl+Shift+S"))
        save_as_action.triggered.connect(self._save_document_as)
        file_menu.addAction(save_as_action)

        file_menu.addSeparator()

        self._close_action = QAction("&Close", self)
        self._close_action.setShortcut(QKeySequence("Ctrl+W"))
        self._close_action.triggered.connect(self._close_document)
        self._close_action.setEnabled(False)
        file_menu.addAction(self._close_action)

        file_menu.addSeparator()

        file_menu.addSeparator()

        print_action = QAction("&Print...", self)
        print_action.setShortcut(QKeySequence.StandardKey.Print)
        print_action.triggered.connect(lambda: print_document(self._document, self))
        file_menu.addAction(print_action)

        print_preview_action = QAction("Print Pre&view...", self)
        print_preview_action.triggered.connect(lambda: print_preview(self._document, self))
        file_menu.addAction(print_preview_action)

        file_menu.addSeparator()

        quit_action = QAction("&Quit", self)
        quit_action.setShortcut(QKeySequence.StandardKey.Quit)
        quit_action.triggered.connect(self.close)
        file_menu.addAction(quit_action)

        # -- Edit menu --
        edit_menu = menubar.addMenu("&Edit")

        self._undo_action = QAction("&Undo", self)
        self._undo_action.setShortcut(QKeySequence.StandardKey.Undo)
        self._undo_action.triggered.connect(self._history.undo)
        self._undo_action.setEnabled(False)
        edit_menu.addAction(self._undo_action)

        self._redo_action = QAction("&Redo", self)
        self._redo_action.setShortcut(QKeySequence("Ctrl+Y"))
        self._redo_action.triggered.connect(self._history.redo)
        self._redo_action.setEnabled(False)
        edit_menu.addAction(self._redo_action)

        edit_menu.addSeparator()

        find_action = QAction("&Find...", self)
        find_action.setShortcut(QKeySequence.StandardKey.Find)
        find_action.triggered.connect(self._search_bar.activate)
        edit_menu.addAction(find_action)

        copy_action = QAction("&Copy Text", self)
        copy_action.setShortcut(QKeySequence.StandardKey.Copy)
        copy_action.triggered.connect(self._copy_page_text)
        edit_menu.addAction(copy_action)

        # -- View menu --
        view_menu = menubar.addMenu("&View")

        zoom_in_action = QAction("Zoom &In", self)
        zoom_in_action.setShortcut(QKeySequence("Ctrl+="))
        zoom_in_action.triggered.connect(self._page_view.zoom_in)
        view_menu.addAction(zoom_in_action)

        zoom_out_action = QAction("Zoom &Out", self)
        zoom_out_action.setShortcut(QKeySequence("Ctrl+-"))
        zoom_out_action.triggered.connect(self._page_view.zoom_out)
        view_menu.addAction(zoom_out_action)

        view_menu.addSeparator()

        fit_width_action = QAction("Fit &Width", self)
        fit_width_action.setShortcut(QKeySequence("Ctrl+Shift+W"))
        fit_width_action.triggered.connect(self._page_view.set_zoom_fit_width)
        view_menu.addAction(fit_width_action)

        fit_page_action = QAction("Fit &Page", self)
        fit_page_action.setShortcut(QKeySequence("Ctrl+Shift+P"))
        fit_page_action.triggered.connect(self._page_view.set_zoom_fit_page)
        view_menu.addAction(fit_page_action)

        view_menu.addSeparator()

        rotate_cw_action = QAction("Rotate &Clockwise", self)
        rotate_cw_action.setShortcut(QKeySequence("Ctrl+R"))
        rotate_cw_action.triggered.connect(lambda: self._rotate_page(90))
        view_menu.addAction(rotate_cw_action)

        rotate_ccw_action = QAction("Rotate C&ounter-Clockwise", self)
        rotate_ccw_action.setShortcut(QKeySequence("Ctrl+Shift+R"))
        rotate_ccw_action.triggered.connect(lambda: self._rotate_page(-90))
        view_menu.addAction(rotate_ccw_action)

        view_menu.addSeparator()

        self._dashboard_action = QAction("&Robustness Dashboard", self)
        self._dashboard_action.setCheckable(True)
        self._dashboard_action.triggered.connect(
            lambda checked: self._dashboard.setVisible(checked)
        )
        view_menu.addAction(self._dashboard_action)

        view_menu.addSeparator()

        theme_menu = view_menu.addMenu("&Theme")
        for theme_name in ["System", "Light", "Dark"]:
            theme_action = QAction(theme_name, self)
            theme_action.triggered.connect(
                lambda checked, t=theme_name.lower(): self._set_theme(t)
            )
            theme_menu.addAction(theme_action)

        # -- Navigate menu --
        nav_menu = menubar.addMenu("&Navigate")

        go_to_page_action = QAction("&Go to Page...", self)
        go_to_page_action.setShortcut(QKeySequence("Ctrl+G"))
        go_to_page_action.triggered.connect(self._go_to_page)
        nav_menu.addAction(go_to_page_action)

        nav_menu.addSeparator()

        first_page_action = QAction("&First Page", self)
        first_page_action.setShortcut(QKeySequence.StandardKey.MoveToStartOfDocument)
        first_page_action.triggered.connect(lambda: self._page_view.go_to_page(0))
        nav_menu.addAction(first_page_action)

        last_page_action = QAction("&Last Page", self)
        last_page_action.setShortcut(QKeySequence.StandardKey.MoveToEndOfDocument)
        last_page_action.triggered.connect(
            lambda: self._page_view.go_to_page(self._document.page_count - 1) if self._document.is_open else None
        )
        nav_menu.addAction(last_page_action)

        # -- Annotate menu --
        annot_menu = menubar.addMenu("&Annotate")

        sticky_action = QAction("&Sticky Note", self)
        sticky_action.triggered.connect(lambda: self._add_annotation(AnnotationType.STICKY_NOTE))
        annot_menu.addAction(sticky_action)

        freetext_action = QAction("&Free Text", self)
        freetext_action.triggered.connect(lambda: self._add_annotation(AnnotationType.FREE_TEXT))
        annot_menu.addAction(freetext_action)

        annot_menu.addSeparator()

        highlight_action = QAction("&Highlight", self)
        highlight_action.triggered.connect(lambda: self._add_annotation(AnnotationType.HIGHLIGHT))
        annot_menu.addAction(highlight_action)

        underline_action = QAction("&Underline", self)
        underline_action.triggered.connect(lambda: self._add_annotation(AnnotationType.UNDERLINE))
        annot_menu.addAction(underline_action)

        strikethrough_action = QAction("S&trikethrough", self)
        strikethrough_action.triggered.connect(lambda: self._add_annotation(AnnotationType.STRIKETHROUGH))
        annot_menu.addAction(strikethrough_action)

        annot_menu.addSeparator()

        rect_action = QAction("&Rectangle", self)
        rect_action.triggered.connect(lambda: self._add_annotation(AnnotationType.SQUARE))
        annot_menu.addAction(rect_action)

        circle_action = QAction("&Circle", self)
        circle_action.triggered.connect(lambda: self._add_annotation(AnnotationType.CIRCLE))
        annot_menu.addAction(circle_action)

        line_action = QAction("&Line", self)
        line_action.triggered.connect(lambda: self._add_annotation(AnnotationType.LINE))
        annot_menu.addAction(line_action)

        arrow_action = QAction("&Arrow", self)
        arrow_action.triggered.connect(lambda: self._add_annotation(AnnotationType.ARROW))
        annot_menu.addAction(arrow_action)

        # -- Page menu --
        page_menu = menubar.addMenu("&Page")

        delete_page_action = QAction("&Delete Current Page", self)
        delete_page_action.triggered.connect(self._delete_current_page)
        page_menu.addAction(delete_page_action)

        duplicate_page_action = QAction("D&uplicate Current Page", self)
        duplicate_page_action.triggered.connect(self._duplicate_current_page)
        page_menu.addAction(duplicate_page_action)

        page_menu.addSeparator()

        insert_pages_action = QAction("&Insert Pages from File...", self)
        insert_pages_action.triggered.connect(self._insert_pages_from_file)
        page_menu.addAction(insert_pages_action)

        extract_pages_action = QAction("&Extract Pages to File...", self)
        extract_pages_action.triggered.connect(self._extract_pages)
        page_menu.addAction(extract_pages_action)

        # -- Help menu --
        help_menu = menubar.addMenu("&Help")

        diag_action = QAction("Export &Diagnostic Report...", self)
        diag_action.triggered.connect(self._export_diagnostics)
        help_menu.addAction(diag_action)

        update_action = QAction("Check for &Updates...", self)
        update_action.triggered.connect(self._check_for_updates)
        help_menu.addAction(update_action)

        help_menu.addSeparator()

        about_action = QAction("&About", self)
        about_action.triggered.connect(self._show_about)
        help_menu.addAction(about_action)

    def _setup_toolbar(self) -> None:
        toolbar = QToolBar("Main Toolbar")
        toolbar.setMovable(False)
        toolbar.setIconSize(QSize(20, 20))
        self.addToolBar(toolbar)

        toolbar.addAction(self._open_action)
        toolbar.addAction(self._save_action)
        toolbar.addSeparator()

        # Zoom controls
        toolbar.addAction("−", self._page_view.zoom_out)

        self._zoom_combo = QComboBox()
        self._zoom_combo.setEditable(True)
        self._zoom_combo.setFixedWidth(90)
        zoom_presets = ["Fit Width", "Fit Page", "50%", "75%", "100%", "125%", "150%", "200%", "300%", "400%"]
        self._zoom_combo.addItems(zoom_presets)
        self._zoom_combo.setCurrentText("Fit Width")
        self._zoom_combo.activated.connect(self._on_zoom_combo)
        self._zoom_combo.lineEdit().returnPressed.connect(self._on_zoom_combo_enter)
        toolbar.addWidget(self._zoom_combo)

        toolbar.addAction("+", self._page_view.zoom_in)

        toolbar.addSeparator()

        # Page navigation
        toolbar.addAction("⟲", lambda: self._rotate_page(-90))
        toolbar.addAction("⟳", lambda: self._rotate_page(90))

        toolbar.addSeparator()

        # Page indicator
        self._page_label = QLabel(" Page: - / - ")
        toolbar.addWidget(self._page_label)

    def _setup_statusbar(self) -> None:
        self._status_label = QLabel("Ready")
        self.statusBar().addWidget(self._status_label)

        self._zoom_label = QLabel("")
        self.statusBar().addPermanentWidget(self._zoom_label)

    def _connect_signals(self) -> None:
        self._document.loaded.connect(self._on_document_loaded)
        self._document.closed.connect(self._on_document_closed)
        self._document.password_needed.connect(self._on_password_needed)
        self._page_view.current_page_changed.connect(self._on_page_changed)
        self._page_view.zoom_changed.connect(self._on_zoom_changed)
        self._thumbnail_sidebar.page_clicked.connect(self._page_view.go_to_page)
        self._history.changed.connect(self._on_history_changed)
        self._search_bar.search_requested.connect(self._do_search)
        self._search_bar.next_match.connect(self._next_match)
        self._search_bar.prev_match.connect(self._prev_match)
        self._search_bar.closed.connect(self._clear_search)

    # -- actions --

    def _open_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Open PDF", "", "PDF Files (*.pdf);;All Files (*)"
        )
        if path:
            self._load_document(path)

    def _load_document(self, path: str, password: str = "") -> None:
        try:
            self._document.open(path, password=password)
            self._add_to_recent(path)
        except Exception as exc:
            log.error("Failed to open %s: %s", path, exc)
            QMessageBox.critical(self, "Error", f"Failed to open file:\n{exc}")

    def _close_document(self) -> None:
        self._page_view.clear_document()
        self._thumbnail_sidebar.clear_document()
        self._dashboard.clear()
        self._dashboard.setVisible(False)
        self._clear_search()
        self._text_pipeline = None
        self._document.close()
        self._history.clear()

    def _on_document_loaded(self) -> None:
        self._page_view.set_document(self._document)
        self._thumbnail_sidebar.set_document(self._document)
        self._close_action.setEnabled(True)
        self._save_action.setEnabled(False)
        self._has_page_changes = False
        self._update_page_label()
        title = self._document.path.name if self._document.path else "PDF Editor"
        self.setWindowTitle(f"{title} - PDF Editor")

        # Update robustness dashboard
        status_map = self._document.page_status_map
        self._dashboard.set_status_map(status_map)
        # Show dashboard if any page has issues
        from src.pipeline.repair import PageStatus
        has_issues = any(
            s != PageStatus.CLEAN
            for s in status_map.all_statuses().values()
        )
        self._dashboard.setVisible(has_issues)

        # Initialize text extraction pipeline
        if self._document.path and self._document.pdf:
            self._text_pipeline = TextExtractionPipeline(
                self._document.path, self._document.pdf
            )

        # Build status message
        repair = self._document.repair_result
        msg = f"Opened: {self._document.page_count} pages"
        if repair and repair.repair_method != "recover":
            msg += f" (repaired via {repair.repair_method})"
        if repair and repair.warnings:
            msg += f" | {len(repair.warnings)} warning(s)"
        self._status_label.setText(msg)

    def _on_document_closed(self) -> None:
        self._close_action.setEnabled(False)
        self._page_label.setText(" Page: - / - ")
        self.setWindowTitle("PDF Editor")
        self._status_label.setText("Ready")
        self._zoom_label.setText("")
        self._dashboard.clear()
        self._dashboard.setVisible(False)

    def _on_password_needed(self, filename: str) -> None:
        max_attempts = 3
        for attempt in range(1, max_attempts + 1):
            dlg = PasswordDialog(filename, attempt, max_attempts, self)
            if dlg.exec() != QDialog.DialogCode.Accepted:
                return
            try:
                self._document.open(self._document.path, password=dlg.password)
                self._add_to_recent(str(self._document.path))
                return
            except Exception as exc:
                if attempt == max_attempts:
                    QMessageBox.critical(
                        self, "Error",
                        f"Failed to open encrypted file after {max_attempts} attempts.\n{exc}",
                    )

    def _on_page_changed(self, page_index: int) -> None:
        self._update_page_label()
        self._thumbnail_sidebar.set_current_page(page_index)

    def _on_zoom_changed(self, percent: float) -> None:
        self._zoom_label.setText(f"Zoom: {percent:.0f}%")
        # Update combo text without triggering signals
        self._zoom_combo.blockSignals(True)
        self._zoom_combo.setCurrentText(f"{percent:.0f}%")
        self._zoom_combo.blockSignals(False)

    def _on_history_changed(self) -> None:
        self._undo_action.setEnabled(self._history.can_undo)
        self._redo_action.setEnabled(self._history.can_redo)
        undo_text = f"Undo {self._history.undo_description}" if self._history.can_undo else "Undo"
        redo_text = f"Redo {self._history.redo_description}" if self._history.can_redo else "Redo"
        self._undo_action.setText(undo_text)
        self._redo_action.setText(redo_text)

    def _update_page_label(self) -> None:
        if self._document.is_open:
            current = self._page_view.current_page + 1
            total = self._document.page_count
            self._page_label.setText(f" Page: {current} / {total} ")

    def _go_to_page(self) -> None:
        if not self._document.is_open:
            return
        dlg = GoToPageDialog(self._page_view.current_page, self._document.page_count, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._page_view.go_to_page(dlg.spin.value() - 1)

    def _rotate_page(self, degrees: int) -> None:
        if not self._document.is_open:
            return
        idx = self._page_view.current_page
        current = self._document.get_rotation(idx)
        self._document.set_rotation(idx, current + degrees)
        self._page_view._cache.invalidate_page(idx)
        self._page_view._recalculate_layout()
        self._page_view._request_visible_renders()
        self._page_view.viewport().update()

    def _on_zoom_combo(self, index: int) -> None:
        text = self._zoom_combo.currentText()
        self._apply_zoom_text(text)

    def _on_zoom_combo_enter(self) -> None:
        text = self._zoom_combo.currentText()
        self._apply_zoom_text(text)

    def _apply_zoom_text(self, text: str) -> None:
        text = text.strip()
        if text == "Fit Width":
            self._page_view.set_zoom_fit_width()
        elif text == "Fit Page":
            self._page_view.set_zoom_fit_page()
        else:
            text = text.replace("%", "").strip()
            try:
                percent = float(text)
                self._page_view.set_zoom_percent(percent)
            except ValueError:
                pass

    def _show_about(self) -> None:
        QMessageBox.about(
            self,
            "About PDF Editor",
            f"PDF Editor v{APP_VERSION}\n\n"
            "A robust PDF reader and editor.\n\n"
            "This application uses Qt6 (LGPLv3), pikepdf (MPL-2.0), "
            "and other open-source libraries.",
        )

    def _set_theme(self, theme: str) -> None:
        apply_theme(QApplication.instance(), theme)
        save_theme(theme)
        self._status_label.setText(f"Theme: {theme}")

    def _export_diagnostics(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "Export Diagnostic Report", "pdfeditor_diagnostics.zip", "ZIP Files (*.zip)"
        )
        if path:
            export_diagnostic_report(self._document, path)
            self._status_label.setText(f"Diagnostic report exported to {Path(path).name}")

    def _check_for_updates(self) -> None:
        self._status_label.setText("Checking for updates...")
        QApplication.processEvents()
        info = check_for_updates()
        if info.available:
            QMessageBox.information(
                self, "Update Available",
                f"A new version is available: v{info.latest_version}\n"
                f"Current version: v{info.current_version}\n\n"
                f"{info.release_notes[:500] if info.release_notes else ''}",
            )
        else:
            QMessageBox.information(
                self, "Up to Date",
                f"You are running the latest version (v{APP_VERSION}).",
            )
        self._status_label.setText("Ready")

    # -- recent files --

    def _get_recent_files(self) -> list[str]:
        data = self._settings.value("recent_files", "[]")
        if isinstance(data, list):
            return data
        try:
            return json.loads(data)
        except (json.JSONDecodeError, TypeError):
            return []

    def _add_to_recent(self, path: str) -> None:
        recent = self._get_recent_files()
        path = str(Path(path).resolve())
        if path in recent:
            recent.remove(path)
        recent.insert(0, path)
        recent = recent[:MAX_RECENT_FILES]
        self._settings.setValue("recent_files", json.dumps(recent))
        self._update_recent_menu()

    def _update_recent_menu(self) -> None:
        self._recent_menu.clear()
        recent = self._get_recent_files()
        if not recent:
            no_recent = QAction("(No recent files)", self)
            no_recent.setEnabled(False)
            self._recent_menu.addAction(no_recent)
            return
        for filepath in recent:
            p = Path(filepath)
            action = QAction(p.name, self)
            action.setToolTip(str(p))
            action.setData(filepath)
            action.triggered.connect(lambda checked, fp=filepath: self._load_document(fp))
            self._recent_menu.addAction(action)

    # -- search --

    def _do_search(self, query: str, case_sensitive: bool, whole_word: bool) -> None:
        if not self._text_pipeline:
            self._search_bar.set_match_info(0, 0)
            return

        self._search_matches = self._text_pipeline.search(query, case_sensitive, whole_word)
        self._current_match = 0 if self._search_matches else -1

        # Build highlight rects from match char positions
        highlights = []
        for match in self._search_matches:
            if match.chars:
                # Use actual char positions
                for char in match.chars:
                    highlights.append((match.page_index, char.x, char.y - char.h, char.w, char.h))
            else:
                # No char positions -- highlight cannot be placed precisely
                # Use a rough estimate based on page size
                pass

        self._page_view.set_search_highlights(highlights)

        if self._search_matches:
            self._page_view.set_current_highlight(0)
            self._search_bar.set_match_info(0, len(self._search_matches))
            # Navigate to first match page
            self._page_view.go_to_page(self._search_matches[0].page_index)
        else:
            self._search_bar.set_match_info(0, 0)

        self._status_label.setText(f"Found {len(self._search_matches)} match(es) for '{query}'")

    def _next_match(self) -> None:
        if not self._search_matches:
            return
        self._current_match = (self._current_match + 1) % len(self._search_matches)
        # Find the highlight index corresponding to this match
        highlight_idx = self._match_to_highlight_index(self._current_match)
        self._page_view.set_current_highlight(highlight_idx)
        self._search_bar.set_match_info(self._current_match, len(self._search_matches))

    def _prev_match(self) -> None:
        if not self._search_matches:
            return
        self._current_match = (self._current_match - 1) % len(self._search_matches)
        highlight_idx = self._match_to_highlight_index(self._current_match)
        self._page_view.set_current_highlight(highlight_idx)
        self._search_bar.set_match_info(self._current_match, len(self._search_matches))

    def _match_to_highlight_index(self, match_idx: int) -> int:
        """Map a match index to the first highlight rect index for that match."""
        idx = 0
        for i, match in enumerate(self._search_matches):
            if i == match_idx:
                return idx
            n_chars = max(len(match.chars), 0)
            idx += n_chars if n_chars else 0
        return idx

    def _clear_search(self) -> None:
        self._search_matches.clear()
        self._current_match = -1
        self._page_view.clear_search_highlights()

    def _copy_page_text(self) -> None:
        """Copy the current page's extracted text to the clipboard."""
        if not self._text_pipeline or not self._document.is_open:
            return
        page_text = self._text_pipeline.extract(self._page_view.current_page)
        if page_text.text:
            clipboard = QGuiApplication.clipboard()
            clipboard.setText(page_text.text)
            self._status_label.setText(
                f"Copied text from page {self._page_view.current_page + 1} ({len(page_text.text)} chars)"
            )

    # -- save --

    def _save_document(self) -> None:
        if not self._document.is_open:
            return
        pikepdf_handle = self._document._pikepdf
        if pikepdf_handle is None:
            QMessageBox.warning(self, "Save", "No pikepdf handle available for saving.")
            return

        path = self._document.path
        # Check for signatures
        if has_digital_signatures(pikepdf_handle):
            reply = QMessageBox.warning(
                self, "Digital Signatures",
                "This document contains digital signatures.\n"
                "Saving will invalidate them. Continue?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return

        create_backup(path)

        if self._has_page_changes:
            result = save_full(pikepdf_handle, path)
        else:
            result = save_incremental(pikepdf_handle, path)

        if result.success:
            self._status_label.setText(f"Saved: {path.name}")
            self._has_page_changes = False
        else:
            QMessageBox.critical(self, "Save Error", f"Failed to save:\n{result.error}")

    def _save_document_as(self) -> None:
        if not self._document.is_open:
            return
        pikepdf_handle = self._document._pikepdf
        if pikepdf_handle is None:
            return

        path, _ = QFileDialog.getSaveFileName(
            self, "Save PDF As", "", "PDF Files (*.pdf)"
        )
        if not path:
            return

        result = save_as(pikepdf_handle, path)
        if result.success:
            self._status_label.setText(f"Saved as: {Path(path).name}")
        else:
            QMessageBox.critical(self, "Save Error", f"Failed to save:\n{result.error}")

    # -- annotations --

    def _add_annotation(self, annot_type: AnnotationType) -> None:
        if not self._document.is_open or self._document._pikepdf is None:
            return

        page_idx = self._page_view.current_page
        pw, ph = self._document.page_size(page_idx)

        # Default annotation rect: center of page, reasonable size
        cx, cy = pw / 2, ph / 2
        match annot_type:
            case AnnotationType.STICKY_NOTE:
                rect = (cx - 12, cy - 12, cx + 12, cy + 12)
                contents = "Note"
            case AnnotationType.FREE_TEXT:
                rect = (cx - 100, cy - 20, cx + 100, cy + 20)
                contents = "Text"
            case AnnotationType.HIGHLIGHT | AnnotationType.UNDERLINE | AnnotationType.STRIKETHROUGH:
                rect = (72, cy - 6, pw - 72, cy + 6)
                contents = ""
            case AnnotationType.SQUARE:
                rect = (cx - 50, cy - 50, cx + 50, cy + 50)
                contents = ""
            case AnnotationType.CIRCLE:
                rect = (cx - 40, cy - 40, cx + 40, cy + 40)
                contents = ""
            case AnnotationType.LINE:
                rect = (cx - 80, cy, cx + 80, cy)
                contents = ""
            case AnnotationType.ARROW:
                rect = (cx - 80, cy, cx + 80, cy)
                contents = ""
            case _:
                rect = (cx - 50, cy - 50, cx + 50, cy + 50)
                contents = ""

        data = AnnotationData(
            annot_type=annot_type,
            page_index=page_idx,
            rect=rect,
            color=Color(1.0, 1.0, 0.0),  # yellow
            contents=contents,
        )

        if annot_type in (AnnotationType.LINE, AnnotationType.ARROW):
            data.line_start = (rect[0], rect[1])
            data.line_end = (rect[2], rect[3])

        if annot_type in (AnnotationType.HIGHLIGHT, AnnotationType.UNDERLINE, AnnotationType.STRIKETHROUGH):
            data.quad_points = [(rect[0], rect[3], rect[2], rect[3], rect[0], rect[1], rect[2], rect[1])]

        cmd = AddAnnotationCommand(self._document._pikepdf, data)
        self._history.execute(cmd)
        self._save_action.setEnabled(True)
        self._status_label.setText(f"Added {annot_type.name.lower().replace('_', ' ')} to page {page_idx + 1}")

    # -- page management --

    def _delete_current_page(self) -> None:
        if not self._document.is_open or self._document._pikepdf is None:
            return
        if self._document.page_count <= 1:
            QMessageBox.warning(self, "Delete Page", "Cannot delete the last remaining page.")
            return

        page_idx = self._page_view.current_page
        reply = QMessageBox.question(
            self, "Delete Page",
            f"Delete page {page_idx + 1}?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        cmd = DeletePageCommand(self._document._pikepdf, page_idx)
        self._history.execute(cmd)
        self._has_page_changes = True
        self._save_action.setEnabled(True)
        self._refresh_after_page_change()

    def _duplicate_current_page(self) -> None:
        if not self._document.is_open or self._document._pikepdf is None:
            return

        page_idx = self._page_view.current_page
        cmd = DuplicatePageCommand(self._document._pikepdf, page_idx)
        self._history.execute(cmd)
        self._has_page_changes = True
        self._save_action.setEnabled(True)
        self._refresh_after_page_change()

    def _insert_pages_from_file(self) -> None:
        if not self._document.is_open or self._document._pikepdf is None:
            return

        path, _ = QFileDialog.getOpenFileName(
            self, "Insert Pages from PDF", "", "PDF Files (*.pdf)"
        )
        if not path:
            return

        insert_at = self._page_view.current_page + 1
        cmd = InsertPagesFromFileCommand(self._document._pikepdf, path, insert_at)
        self._history.execute(cmd)
        self._has_page_changes = True
        self._save_action.setEnabled(True)
        self._refresh_after_page_change()

    def _extract_pages(self) -> None:
        if not self._document.is_open or self._document._pikepdf is None:
            return

        path, _ = QFileDialog.getSaveFileName(
            self, "Extract Current Page to PDF", "", "PDF Files (*.pdf)"
        )
        if not path:
            return

        page_idx = self._page_view.current_page
        ExtractPagesCommand.execute(self._document._pikepdf, [page_idx], path)
        self._status_label.setText(f"Extracted page {page_idx + 1} to {Path(path).name}")

    def _refresh_after_page_change(self) -> None:
        """Reload the viewer after page structure changes."""
        # Re-open the pdfium document from the pikepdf state
        import tempfile
        import pypdfium2 as pdfium
        from src.viewer.page_renderer import _render_lock

        if self._document._pikepdf is None:
            return

        # Wait for any in-flight renders
        self._page_view.clear_document()
        self._thumbnail_sidebar.clear_document()

        # Save pikepdf to temp, re-open with pdfium
        tmp = tempfile.mktemp(suffix=".pdf")
        self._document._pikepdf.save(tmp)

        if self._document._pdf is not None:
            with _render_lock:
                self._document._pdf.close()

        with _render_lock:
            self._document._pdf = pdfium.PdfDocument(tmp)

        if self._document._temp_path and self._document._temp_path.exists():
            try:
                self._document._temp_path.unlink()
            except Exception:
                pass
        self._document._temp_path = Path(tmp)

        # Re-attach the viewer
        self._page_view.set_document(self._document)
        self._thumbnail_sidebar.set_document(self._document)
        self._update_page_label()
        self._status_label.setText(f"Pages: {self._document.page_count}")

    # -- keyboard --

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_PageDown:
            page = min(self._page_view.current_page + 1, self._document.page_count - 1) if self._document.is_open else 0
            self._page_view.go_to_page(page)
        elif event.key() == Qt.Key.Key_PageUp:
            page = max(self._page_view.current_page - 1, 0) if self._document.is_open else 0
            self._page_view.go_to_page(page)
        else:
            super().keyPressEvent(event)
