"""Diagnostic report export for bug reporting."""
from __future__ import annotations

import io
import logging
import platform
import sys
import zipfile
from datetime import datetime
from pathlib import Path

from src.document.document import Document

log = logging.getLogger("pdfeditor.diagnostics")

LOG_DIR = Path.home() / ".pdfeditor" / "logs"


def export_diagnostic_report(document: Document | None, output_path: str | Path) -> Path:
    """Bundle diagnostic information into a ZIP file."""
    output_path = Path(output_path)

    with zipfile.ZipFile(str(output_path), "w", zipfile.ZIP_DEFLATED) as zf:
        # System info
        zf.writestr("system_info.txt", _system_info())

        # Log files (anonymize paths)
        _add_log_files(zf)

        # Document info (if open)
        if document and document.is_open:
            zf.writestr("document_info.txt", _document_info(document))

            # Page status map
            status_map = document.page_status_map
            statuses = status_map.all_statuses()
            if statuses:
                lines = [f"Page {i+1}: {s.value}" for i, s in sorted(statuses.items())]
                zf.writestr("page_status.txt", "\n".join(lines))

    log.info("Diagnostic report exported to %s", output_path)
    return output_path


def _system_info() -> str:
    lines = [
        f"Date: {datetime.now().isoformat()}",
        f"Platform: {platform.platform()}",
        f"Python: {sys.version}",
        f"Architecture: {platform.machine()}",
    ]

    try:
        import PySide6
        lines.append(f"PySide6: {PySide6.__version__}")
    except Exception:
        pass

    try:
        import pypdfium2
        lines.append(f"pypdfium2: {pypdfium2.V_PYPDFIUM2}")
    except Exception:
        pass

    try:
        import pikepdf
        lines.append(f"pikepdf: {pikepdf.__version__}")
    except Exception:
        pass

    try:
        import pdfminer
        lines.append(f"pdfminer.six: {pdfminer.__version__}")
    except Exception:
        pass

    try:
        import psutil
        mem = psutil.virtual_memory()
        lines.append(f"RAM: {mem.total / (1024**3):.1f} GB total, {mem.available / (1024**3):.1f} GB available")
    except ImportError:
        pass

    return "\n".join(lines)


def _document_info(document: Document) -> str:
    lines = [
        f"Filename: {document.path.name if document.path else 'unknown'}",
        f"Page count: {document.page_count}",
    ]

    repair = document.repair_result
    if repair:
        lines.append(f"Repair method: {repair.repair_method}")
        if repair.warnings:
            lines.append(f"Warnings: {len(repair.warnings)}")
            for w in repair.warnings:
                lines.append(f"  - {w}")

    # Font info from pikepdf (no actual content)
    if document._pikepdf:
        try:
            from src.pipeline.fonts import audit_document_fonts
            fonts = audit_document_fonts(document._pikepdf)
            if fonts:
                lines.append(f"Fonts across {len(fonts)} pages:")
                for page_idx, page_fonts in sorted(fonts.items()):
                    for f in page_fonts:
                        status = "embedded" if f.embedded else f"MISSING (sub: {f.substitute})"
                        lines.append(f"  Page {page_idx+1}: {f.name} [{f.subtype}] - {status}")
        except Exception:
            pass

    return "\n".join(lines)


def _add_log_files(zf: zipfile.ZipFile) -> None:
    """Add log files to the ZIP, anonymizing file paths."""
    if not LOG_DIR.exists():
        return

    for log_file in LOG_DIR.glob("pdfeditor.log*"):
        try:
            content = log_file.read_text(encoding="utf-8", errors="replace")
            # Anonymize: replace full paths with just filenames
            import re
            content = re.sub(
                r'(?:\/[^\s:]+\/|[A-Z]:\\[^\s:]+\\)([^\s\/:]+\.pdf)',
                r'\1',
                content,
            )
            zf.writestr(f"logs/{log_file.name}", content)
        except Exception:
            pass
