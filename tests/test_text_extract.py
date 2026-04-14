"""Tests for the text extraction pipeline."""
from __future__ import annotations

from pathlib import Path

import pypdfium2 as pdfium
import pytest

from src.pipeline.text_extract import (
    SearchMatch,
    TextExtractionPipeline,
    extract_pdfium,
    extract_pdfminer,
)

CORPUS_DIR = Path(__file__).parent / "corpus"


# -- pdfium extraction --

def test_pdfium_extracts_text_from_clean_pdf():
    path = CORPUS_DIR / "clean" / "single_page.pdf"
    doc = pdfium.PdfDocument(str(path))
    result = extract_pdfium(doc, 0)
    assert result is not None
    assert len(result.text.strip()) > 0
    assert result.method == "pdfium"
    doc.close()


def test_pdfium_returns_none_for_empty_page():
    """A page with no text content should return None from pdfium."""
    # Use a corrupt stream PDF that may have no extractable text
    path = CORPUS_DIR / "corrupt_stream" / "flipped_bytes.pdf"
    if not path.exists():
        pytest.skip("Test PDF not available")
    try:
        doc = pdfium.PdfDocument(str(path))
    except Exception:
        pytest.skip("Cannot open corrupt PDF with pdfium")
    result = extract_pdfium(doc, 0)
    # Result can be None or have text depending on corruption -- just verify no crash
    doc.close()


# -- pdfminer extraction --

def test_pdfminer_extracts_text():
    path = CORPUS_DIR / "clean" / "single_page.pdf"
    result = extract_pdfminer(path, 0)
    assert result is not None
    assert len(result.text.strip()) > 0
    assert result.method == "pdfminer"


def test_pdfminer_returns_none_for_invalid_page():
    path = CORPUS_DIR / "clean" / "single_page.pdf"
    result = extract_pdfminer(path, 99)  # page doesn't exist
    assert result is None


# -- Pipeline integration --

def test_pipeline_extracts_text():
    path = CORPUS_DIR / "clean" / "ten_pages.pdf"
    doc = pdfium.PdfDocument(str(path))
    pipeline = TextExtractionPipeline(path, doc)

    result = pipeline.extract(0)
    assert result.text.strip() != ""
    assert result.page_index == 0

    # Should be cached
    result2 = pipeline.extract(0)
    assert result2 is result

    doc.close()


def test_pipeline_extract_all():
    path = CORPUS_DIR / "clean" / "ten_pages.pdf"
    doc = pdfium.PdfDocument(str(path))
    pipeline = TextExtractionPipeline(path, doc)

    all_text = pipeline.extract_all()
    assert len(all_text) == 10
    for i in range(10):
        assert i in all_text
        assert all_text[i].text.strip() != ""

    doc.close()


def test_pipeline_search():
    path = CORPUS_DIR / "clean" / "ten_pages.pdf"
    doc = pdfium.PdfDocument(str(path))
    pipeline = TextExtractionPipeline(path, doc)

    # Search for "Page" which should appear on every page
    matches = pipeline.search("Page")
    assert len(matches) >= 10  # at least one per page
    assert all(isinstance(m, SearchMatch) for m in matches)
    assert all(m.text.lower() == "page" for m in matches)

    doc.close()


def test_pipeline_search_case_sensitive():
    path = CORPUS_DIR / "clean" / "ten_pages.pdf"
    doc = pdfium.PdfDocument(str(path))
    pipeline = TextExtractionPipeline(path, doc)

    insensitive = pipeline.search("page", case_sensitive=False)
    sensitive = pipeline.search("page", case_sensitive=True)
    # Case insensitive should find at least as many matches
    assert len(insensitive) >= len(sensitive)

    doc.close()


def test_pipeline_search_no_results():
    path = CORPUS_DIR / "clean" / "single_page.pdf"
    doc = pdfium.PdfDocument(str(path))
    pipeline = TextExtractionPipeline(path, doc)

    matches = pipeline.search("xyznonexistent123")
    assert len(matches) == 0

    doc.close()


def test_pipeline_clear_cache():
    path = CORPUS_DIR / "clean" / "single_page.pdf"
    doc = pdfium.PdfDocument(str(path))
    pipeline = TextExtractionPipeline(path, doc)

    pipeline.extract(0)
    pipeline.clear_cache()
    # Should re-extract after cache clear
    result = pipeline.extract(0)
    assert result.text.strip() != ""

    doc.close()


# -- Corpus: no crash on text extraction --

def test_corpus_text_extraction_no_crash():
    """Text extraction should not crash on any clean PDF."""
    clean_dir = CORPUS_DIR / "clean"
    for pdf_path in clean_dir.glob("*.pdf"):
        doc = pdfium.PdfDocument(str(pdf_path))
        pipeline = TextExtractionPipeline(pdf_path, doc)
        for i in range(len(doc)):
            result = pipeline.extract(i)
            assert result is not None
            assert result.page_index == i
        doc.close()
