"""Tests for font detection and substitution."""
from __future__ import annotations

from pathlib import Path

import pikepdf
import pytest

from src.pipeline.fonts import (
    FontStatus,
    audit_document_fonts,
    resolve_substitution,
)

CORPUS_DIR = Path(__file__).parent / "corpus"


def test_resolve_substitution_exact_match():
    assert resolve_substitution("Helvetica") == "NotoSans"
    assert resolve_substitution("Arial") == "NotoSans"
    assert resolve_substitution("Times-Roman") == "NotoSerif"
    assert resolve_substitution("Courier") == "NotoSansMono"


def test_resolve_substitution_bold_italic():
    assert resolve_substitution("Helvetica-Bold") == "NotoSans-Bold"
    assert resolve_substitution("Helvetica-BoldOblique") == "NotoSans-BoldItalic"


def test_resolve_substitution_unknown_font():
    # Unknown fonts should fall back to NotoSans
    assert resolve_substitution("SomeRandomFont") == "NotoSans"


def test_resolve_substitution_monospace_heuristic():
    assert resolve_substitution("MonospacedCustom") == "NotoSansMono"
    assert resolve_substitution("ConsolasLike") == "NotoSansMono"


def test_resolve_substitution_serif_heuristic():
    assert resolve_substitution("PalatinoLinotype") == "NotoSerif"


def test_audit_document_fonts_missing():
    path = CORPUS_DIR / "missing_fonts" / "arial_missing.pdf"
    if not path.exists():
        pytest.skip("Missing font test PDF not generated")
    pdf = pikepdf.open(str(path))
    result = audit_document_fonts(pdf)
    pdf.close()
    assert 0 in result  # page 0 should have font info
    fonts = result[0]
    assert len(fonts) > 0
    assert any(f.needs_substitution for f in fonts)
