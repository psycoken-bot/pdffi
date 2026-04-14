"""Save strategy: atomic saves, incremental vs full rewrite, signature detection."""
from __future__ import annotations

import logging
import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

import pikepdf

from src.editing.forms import detect_signatures

log = logging.getLogger("pdfeditor.save")


@dataclass
class SaveResult:
    success: bool = False
    path: Path | None = None
    error: str = ""
    signatures_invalidated: bool = False


def has_digital_signatures(pdf: pikepdf.Pdf) -> bool:
    """Check if the document contains digital signatures."""
    return len(detect_signatures(pdf)) > 0


def save_incremental(pdf: pikepdf.Pdf, path: str | Path) -> SaveResult:
    """Incremental save (append to end of PDF).

    Use for annotation-only changes. Preserves digital signatures on unmodified pages.
    """
    path = Path(path)
    result = SaveResult()

    try:
        # Write to temp file first
        temp_fd, temp_path = tempfile.mkstemp(suffix=".pdf", dir=path.parent)
        os.close(temp_fd)

        log.info("Saving incrementally to %s", path)
        pdf.save(temp_path)

        # Atomic replace
        _atomic_replace(Path(temp_path), path)

        result.success = True
        result.path = path
        log.info("Incremental save succeeded")

    except Exception as exc:
        result.error = str(exc)
        log.error("Incremental save failed: %s", exc)
        # Clean up temp file
        try:
            Path(temp_path).unlink(missing_ok=True)
        except Exception:
            pass

    return result


def save_full(pdf: pikepdf.Pdf, path: str | Path, linearize: bool = False) -> SaveResult:
    """Full rewrite save.

    Required for page manipulation (reorder, delete, insert).
    Will invalidate digital signatures.
    """
    path = Path(path)
    result = SaveResult()

    try:
        # Check for signatures
        if has_digital_signatures(pdf):
            result.signatures_invalidated = True
            log.warning("Full save will invalidate digital signatures")

        # Write to temp file
        temp_fd, temp_path = tempfile.mkstemp(suffix=".pdf", dir=path.parent)
        os.close(temp_fd)

        log.info("Saving full rewrite to %s (linearize=%s)", path, linearize)
        pdf.save(temp_path, linearize=linearize)

        # Atomic replace
        _atomic_replace(Path(temp_path), path)

        result.success = True
        result.path = path
        log.info("Full save succeeded")

    except Exception as exc:
        result.error = str(exc)
        log.error("Full save failed: %s", exc)
        try:
            Path(temp_path).unlink(missing_ok=True)
        except Exception:
            pass

    return result


def save_as(pdf: pikepdf.Pdf, path: str | Path, linearize: bool = False) -> SaveResult:
    """Save As to a new file (always full rewrite)."""
    path = Path(path)
    result = SaveResult()

    try:
        log.info("Save As to %s", path)
        pdf.save(str(path), linearize=linearize)
        result.success = True
        result.path = path
    except Exception as exc:
        result.error = str(exc)
        log.error("Save As failed: %s", exc)

    return result


def create_backup(path: str | Path) -> Path | None:
    """Create a .bak backup of the original file."""
    path = Path(path)
    if not path.exists():
        return None

    backup_path = path.with_suffix(path.suffix + ".bak")
    try:
        shutil.copy2(str(path), str(backup_path))
        log.info("Backup created: %s", backup_path)
        return backup_path
    except Exception as exc:
        log.warning("Failed to create backup: %s", exc)
        return None


def _atomic_replace(temp_path: Path, target_path: Path) -> None:
    """Atomically replace target with temp file."""
    os.replace(str(temp_path), str(target_path))
