#!/usr/bin/env python3
"""Generate a test corpus of broken and well-formed PDFs for testing the repair pipeline."""
from __future__ import annotations

import os
import random
from pathlib import Path

import pikepdf

CORPUS_DIR = Path(__file__).parent.parent / "tests" / "corpus"


def make_simple_page(pdf: pikepdf.Pdf, text: str = "Test Page") -> pikepdf.Page:
    """Create a simple page with text content."""
    content = f"BT /F1 24 Tf 72 700 Td ({text}) Tj ET".encode()
    page_dict = pdf.make_indirect(pikepdf.Dictionary(
        Type=pikepdf.Name.Page,
        MediaBox=[0, 0, 612, 792],
        Contents=pdf.make_stream(content),
        Resources=pikepdf.Dictionary(
            Font=pikepdf.Dictionary(
                F1=pikepdf.Dictionary(
                    Type=pikepdf.Name.Font,
                    Subtype=pikepdf.Name.Type1,
                    BaseFont=pikepdf.Name.Helvetica,
                )
            )
        ),
    ))
    return pikepdf.Page(page_dict)


def generate_clean_pdfs() -> None:
    """Generate well-formed reference PDFs."""
    out = CORPUS_DIR / "clean"
    out.mkdir(parents=True, exist_ok=True)

    # Single page
    pdf = pikepdf.Pdf.new()
    pdf.pages.append(make_simple_page(pdf, "Single Page Document"))
    pdf.save(str(out / "single_page.pdf"))

    # Multi-page
    pdf = pikepdf.Pdf.new()
    for i in range(10):
        pdf.pages.append(make_simple_page(pdf, f"Page {i + 1} of 10"))
    pdf.save(str(out / "ten_pages.pdf"))

    # Large document
    pdf = pikepdf.Pdf.new()
    for i in range(50):
        pdf.pages.append(make_simple_page(pdf, f"Page {i + 1} of 50"))
    pdf.save(str(out / "fifty_pages.pdf"))

    print(f"Generated {3} clean PDFs")


def generate_corrupt_xref_pdfs() -> None:
    """Generate PDFs with broken cross-reference tables."""
    out = CORPUS_DIR / "corrupt_xref"
    out.mkdir(parents=True, exist_ok=True)

    # Create a valid PDF first, then corrupt its xref
    pdf = pikepdf.Pdf.new()
    for i in range(3):
        pdf.pages.append(make_simple_page(pdf, f"Corrupt xref page {i + 1}"))

    valid_path = out / "_temp_valid.pdf"
    pdf.save(str(valid_path))

    raw = valid_path.read_bytes()

    # 1: Truncate the xref table
    xref_pos = raw.rfind(b"xref")
    if xref_pos > 0:
        truncated = raw[:xref_pos] + b"xref\n0 1\n0000000000 65535 f \n"
        truncated += b"trailer\n<< /Size 1 >>\nstartxref\n" + str(xref_pos).encode() + b"\n%%EOF"
        (out / "truncated_xref.pdf").write_bytes(truncated)

    # 2: Replace xref offsets with garbage
    corrupted = raw.replace(b"xref", b"xref\n0 1\n9999999999 00000 n \n", 1)
    (out / "garbage_xref_offsets.pdf").write_bytes(corrupted)

    # 3: Remove xref entirely
    if xref_pos > 0:
        no_xref = raw[:xref_pos] + b"%%EOF"
        (out / "missing_xref.pdf").write_bytes(no_xref)

    # 4: Duplicate xref sections with conflicts
    (out / "duplicate_xref.pdf").write_bytes(raw + raw[xref_pos:])

    valid_path.unlink()
    print(f"Generated {4} corrupt xref PDFs")


def generate_corrupt_stream_pdfs() -> None:
    """Generate PDFs with malformed content streams."""
    out = CORPUS_DIR / "corrupt_stream"
    out.mkdir(parents=True, exist_ok=True)

    # Create valid PDF and corrupt streams
    pdf = pikepdf.Pdf.new()
    for i in range(3):
        pdf.pages.append(make_simple_page(pdf, f"Stream test {i + 1}"))

    valid_path = out / "_temp_valid.pdf"
    pdf.save(str(valid_path))
    raw = valid_path.read_bytes()

    # 1: Flip random bytes in stream data
    corrupted = bytearray(raw)
    stream_pos = raw.find(b"stream\n")
    if stream_pos > 0:
        for _ in range(20):
            pos = stream_pos + random.randint(10, 100)
            if pos < len(corrupted):
                corrupted[pos] = random.randint(0, 255)
    (out / "flipped_bytes.pdf").write_bytes(bytes(corrupted))

    # 2: Truncate a stream mid-way
    endstream_pos = raw.find(b"endstream")
    if endstream_pos > 0 and stream_pos > 0:
        mid = (stream_pos + endstream_pos) // 2
        truncated_stream = raw[:mid] + b"\nendstream\nendobj\n" + raw[raw.find(b"endobj", endstream_pos):]
        (out / "truncated_stream.pdf").write_bytes(truncated_stream)

    # 3: Wrong stream length
    length_corrupted = raw.replace(b"/Length ", b"/Length 99999 /OrigLength ", 1)
    (out / "wrong_length.pdf").write_bytes(length_corrupted)

    valid_path.unlink()
    print(f"Generated {3} corrupt stream PDFs")


def generate_missing_font_pdfs() -> None:
    """Generate PDFs referencing non-embedded fonts."""
    out = CORPUS_DIR / "missing_fonts"
    out.mkdir(parents=True, exist_ok=True)

    # PDF with various non-embedded font references
    for font_name, filename in [
        ("Arial", "arial_missing.pdf"),
        ("TimesNewRoman", "times_missing.pdf"),
        ("Courier", "courier_missing.pdf"),
        ("CustomFont123", "custom_font_missing.pdf"),
    ]:
        pdf = pikepdf.Pdf.new()
        page_dict = pdf.make_indirect(pikepdf.Dictionary(
            Type=pikepdf.Name.Page,
            MediaBox=[0, 0, 612, 792],
            Contents=pdf.make_stream(f"BT /F1 24 Tf 72 700 Td (Missing font: {font_name}) Tj ET".encode()),
            Resources=pikepdf.Dictionary(
                Font=pikepdf.Dictionary(
                    F1=pikepdf.Dictionary(
                        Type=pikepdf.Name.Font,
                        Subtype=pikepdf.Name.Type1,
                        BaseFont=pikepdf.Name("/" + font_name),
                    )
                )
            ),
        ))
        pdf.pages.append(pikepdf.Page(page_dict))
        pdf.save(str(out / filename))

    print(f"Generated {4} missing font PDFs")


def generate_encrypted_pdfs() -> None:
    """Generate password-protected PDFs."""
    out = CORPUS_DIR / "encrypted"
    out.mkdir(parents=True, exist_ok=True)

    # Encrypted with known password
    pdf = pikepdf.Pdf.new()
    pdf.pages.append(make_simple_page(pdf, "Encrypted Content"))
    pdf.save(
        str(out / "password_test123.pdf"),
        encryption=pikepdf.Encryption(owner="owner123", user="test123", R=4),
    )

    # Encrypted with empty password (owner-restricted only)
    pdf = pikepdf.Pdf.new()
    pdf.pages.append(make_simple_page(pdf, "Owner-only encryption"))
    pdf.save(
        str(out / "empty_user_password.pdf"),
        encryption=pikepdf.Encryption(owner="secret", user="", R=4),
    )

    print(f"Generated {2} encrypted PDFs")


def generate_incremental_pdfs() -> None:
    """Generate PDFs with multiple incremental saves."""
    out = CORPUS_DIR / "incremental"
    out.mkdir(parents=True, exist_ok=True)

    pdf = pikepdf.Pdf.new()
    pdf.pages.append(make_simple_page(pdf, "Original content"))
    path = out / "incremental_saves.pdf"
    pdf.save(str(path))

    # Do several incremental saves
    for i in range(3):
        pdf2 = pikepdf.open(str(path), allow_overwriting_input=True)
        pdf2.pages.append(make_simple_page(pdf2, f"Added in save {i + 1}"))
        pdf2.save(str(path))

    print(f"Generated {1} incremental PDFs")


def generate_truncated_pdfs() -> None:
    """Generate truncated files simulating incomplete downloads."""
    out = CORPUS_DIR / "corrupt_xref"
    out.mkdir(parents=True, exist_ok=True)

    pdf = pikepdf.Pdf.new()
    for i in range(5):
        pdf.pages.append(make_simple_page(pdf, f"Page {i + 1}"))

    valid_path = out / "_temp_trunc.pdf"
    pdf.save(str(valid_path))
    raw = valid_path.read_bytes()

    # Truncate at various points
    for pct, name in [(75, "truncated_75pct.pdf"), (50, "truncated_50pct.pdf"), (25, "truncated_25pct.pdf")]:
        cut = len(raw) * pct // 100
        (out / name).write_bytes(raw[:cut])

    valid_path.unlink()
    print(f"Generated {3} truncated PDFs")


def main() -> None:
    print(f"Generating test corpus in {CORPUS_DIR}")
    random.seed(42)  # reproducible

    generate_clean_pdfs()
    generate_corrupt_xref_pdfs()
    generate_corrupt_stream_pdfs()
    generate_missing_font_pdfs()
    generate_encrypted_pdfs()
    generate_incremental_pdfs()
    generate_truncated_pdfs()

    # Count total
    total = sum(1 for f in CORPUS_DIR.rglob("*.pdf") if not f.name.startswith("_"))
    print(f"\nTotal test corpus: {total} PDF files")


if __name__ == "__main__":
    main()
