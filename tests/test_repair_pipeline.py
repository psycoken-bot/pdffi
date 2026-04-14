"""Tests for the PDF repair pipeline."""
from __future__ import annotations

import glob
from pathlib import Path

import pytest

from src.pipeline.repair import PageStatus, RepairPipeline, rescue_streams

CORPUS_DIR = Path(__file__).parent / "corpus"


@pytest.fixture
def pipeline():
    return RepairPipeline()


# -- Clean PDFs should open without issues --

@pytest.mark.parametrize(
    "pdf_path",
    glob.glob(str(CORPUS_DIR / "clean" / "*.pdf")),
    ids=lambda p: Path(p).name,
)
def test_clean_pdfs_open(pipeline, pdf_path):
    result = pipeline.open(pdf_path)
    assert result.success, f"Failed to open clean PDF: {pdf_path}"
    assert result.pdf is not None
    assert len(result.pdf.pages) > 0
    result.pdf.close()


# -- Corrupt xref PDFs should be recoverable --

@pytest.mark.parametrize(
    "pdf_path",
    glob.glob(str(CORPUS_DIR / "corrupt_xref" / "*.pdf")),
    ids=lambda p: Path(p).name,
)
def test_corrupt_xref_opens_or_reports(pipeline, pdf_path):
    result = pipeline.open(pdf_path)
    # Either it recovers or it cleanly reports failure -- no crash
    if result.success:
        assert result.pdf is not None
        result.pdf.close()
    else:
        assert len(result.warnings) > 0


# -- Corrupt stream PDFs --

@pytest.mark.parametrize(
    "pdf_path",
    glob.glob(str(CORPUS_DIR / "corrupt_stream" / "*.pdf")),
    ids=lambda p: Path(p).name,
)
def test_corrupt_stream_opens_or_reports(pipeline, pdf_path):
    result = pipeline.open(pdf_path)
    if result.success:
        assert result.pdf is not None
        result.pdf.close()
    else:
        assert len(result.warnings) > 0


# -- Missing font PDFs should open (fonts handled at render time) --

@pytest.mark.parametrize(
    "pdf_path",
    glob.glob(str(CORPUS_DIR / "missing_fonts" / "*.pdf")),
    ids=lambda p: Path(p).name,
)
def test_missing_font_pdfs_open(pipeline, pdf_path):
    result = pipeline.open(pdf_path)
    assert result.success, f"Failed to open missing font PDF: {pdf_path}"
    assert result.pdf is not None
    result.pdf.close()


# -- Encrypted PDFs --

def test_encrypted_pdf_with_correct_password(pipeline):
    path = CORPUS_DIR / "encrypted" / "password_test123.pdf"
    if not path.exists():
        pytest.skip("Encrypted test PDF not generated")
    result = pipeline.open(path, password="test123")
    assert result.success
    assert result.pdf is not None
    result.pdf.close()


def test_encrypted_pdf_empty_password(pipeline):
    path = CORPUS_DIR / "encrypted" / "empty_user_password.pdf"
    if not path.exists():
        pytest.skip("Encrypted test PDF not generated")
    result = pipeline.open(path, password="")
    assert result.success
    result.pdf.close()


def test_encryption_check(pipeline):
    path = CORPUS_DIR / "encrypted" / "password_test123.pdf"
    if not path.exists():
        pytest.skip("Encrypted test PDF not generated")
    is_enc, needs_pw = pipeline.check_encryption(path)
    assert is_enc is True
    assert needs_pw is True


def test_encryption_check_empty_password(pipeline):
    path = CORPUS_DIR / "encrypted" / "empty_user_password.pdf"
    if not path.exists():
        pytest.skip("Encrypted test PDF not generated")
    is_enc, needs_pw = pipeline.check_encryption(path)
    # pikepdf opens empty-user-password files without error, so it reports as not encrypted
    assert needs_pw is False


# -- Incremental PDFs --

def test_incremental_pdf_opens(pipeline):
    path = CORPUS_DIR / "incremental" / "incremental_saves.pdf"
    if not path.exists():
        pytest.skip("Incremental test PDF not generated")
    result = pipeline.open(path)
    assert result.success
    assert result.pdf is not None
    assert len(result.pdf.pages) == 4  # 1 original + 3 added
    result.pdf.close()


# -- rescue_streams unit test --

def test_rescue_streams_finds_streams():
    # Minimal PDF-like content with a stream
    raw = b"1 0 obj\n<< /Length 5 >>\nstream\nHello\nendstream\nendobj"
    results = rescue_streams(raw)
    assert len(results) == 1
    assert results[0][0] == 1  # object number
    assert b"Hello" in results[0][1]


# -- Full corpus: nothing should crash --

@pytest.mark.parametrize(
    "pdf_path",
    [p for p in glob.glob(str(CORPUS_DIR / "**" / "*.pdf"), recursive=True)
     if not Path(p).name.startswith("_") and "encrypted" not in p],
    ids=lambda p: "/".join(Path(p).parts[-2:]),
)
def test_corpus_no_crash(pipeline, pdf_path):
    """Every non-encrypted file in the corpus must open without crashing."""
    result = pipeline.open(pdf_path)
    if result.pdf is not None:
        result.pdf.close()
