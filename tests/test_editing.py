"""Tests for the editing layer: annotations, page management, save, forms."""
from __future__ import annotations

import tempfile
from pathlib import Path

import pikepdf
import pytest

from src.commands.edit_history import EditHistory
from src.editing.annotations import AnnotationData, AnnotationType, Color, create_annotation, remove_annotation
from src.editing.edit_commands import (
    AddAnnotationCommand,
    DeletePageCommand,
    DuplicatePageCommand,
    ExtractPagesCommand,
    InsertPagesFromFileCommand,
    MovePageCommand,
    RotatePageCommand,
)
from src.editing.forms import FieldType, detect_form_fields
from src.editing.save import save_as, save_full, save_incremental

CORPUS_DIR = Path(__file__).parent / "corpus"


# -- Helper --

def _make_test_pdf(n_pages: int = 3) -> pikepdf.Pdf:
    pdf = pikepdf.Pdf.new()
    for i in range(n_pages):
        page = pdf.make_indirect(pikepdf.Dictionary(
            Type=pikepdf.Name.Page,
            MediaBox=[0, 0, 612, 792],
            Contents=pdf.make_stream(f"BT /F1 12 Tf 72 700 Td (Page {i+1}) Tj ET".encode()),
            Resources=pikepdf.Dictionary(
                Font=pikepdf.Dictionary(
                    F1=pikepdf.Dictionary(Type=pikepdf.Name.Font, Subtype=pikepdf.Name.Type1, BaseFont=pikepdf.Name.Helvetica)
                )
            ),
        ))
        pdf.pages.append(pikepdf.Page(page))
    return pdf


# -- Annotations --

def test_create_sticky_note():
    pdf = _make_test_pdf()
    data = AnnotationData(
        annot_type=AnnotationType.STICKY_NOTE,
        page_index=0,
        rect=(100, 700, 124, 724),
        contents="Test note",
    )
    ref = create_annotation(pdf, 0, data)
    assert ref is not None
    annots = pdf.pages[0].obj.get("/Annots")
    assert annots is not None
    assert len(annots) == 1


def test_create_and_remove_annotation():
    pdf = _make_test_pdf()
    data = AnnotationData(
        annot_type=AnnotationType.SQUARE,
        page_index=0,
        rect=(50, 50, 200, 200),
        color=Color(1, 0, 0),
        border_width=2.0,
    )
    ref = create_annotation(pdf, 0, data)
    assert len(pdf.pages[0].obj["/Annots"]) == 1

    remove_annotation(pdf, 0, ref)
    assert len(pdf.pages[0].obj["/Annots"]) == 0


def test_add_annotation_command_undo():
    pdf = _make_test_pdf()
    history = EditHistory()
    data = AnnotationData(
        annot_type=AnnotationType.FREE_TEXT,
        page_index=0,
        rect=(100, 600, 300, 640),
        contents="Hello",
    )
    cmd = AddAnnotationCommand(pdf, data)
    history.execute(cmd)
    assert len(pdf.pages[0].obj["/Annots"]) == 1

    history.undo()
    assert len(pdf.pages[0].obj["/Annots"]) == 0

    history.redo()
    assert len(pdf.pages[0].obj["/Annots"]) == 1


def test_multiple_annotation_types():
    pdf = _make_test_pdf()
    for annot_type in [
        AnnotationType.HIGHLIGHT,
        AnnotationType.UNDERLINE,
        AnnotationType.STRIKETHROUGH,
        AnnotationType.CIRCLE,
        AnnotationType.LINE,
    ]:
        data = AnnotationData(
            annot_type=annot_type,
            page_index=0,
            rect=(50, 50, 200, 200),
        )
        if annot_type in (AnnotationType.LINE,):
            data.line_start = (50, 50)
            data.line_end = (200, 200)
        if annot_type in (AnnotationType.HIGHLIGHT, AnnotationType.UNDERLINE, AnnotationType.STRIKETHROUGH):
            data.quad_points = [(50, 200, 200, 200, 50, 50, 200, 50)]
        create_annotation(pdf, 0, data)

    assert len(pdf.pages[0].obj["/Annots"]) == 5


# -- Page management --

def test_delete_page_command():
    pdf = _make_test_pdf(3)
    assert len(pdf.pages) == 3

    cmd = DeletePageCommand(pdf, 1)
    cmd.execute()
    assert len(pdf.pages) == 2

    cmd.undo()
    assert len(pdf.pages) == 3


def test_duplicate_page_command():
    pdf = _make_test_pdf(2)
    cmd = DuplicatePageCommand(pdf, 0)
    cmd.execute()
    assert len(pdf.pages) == 3

    cmd.undo()
    assert len(pdf.pages) == 2


def test_move_page_command():
    pdf = _make_test_pdf(3)
    cmd = MovePageCommand(pdf, 0, 2)
    cmd.execute()
    assert len(pdf.pages) == 3

    cmd.undo()
    assert len(pdf.pages) == 3


def test_rotate_page_command():
    pdf = _make_test_pdf(1)
    cmd = RotatePageCommand(pdf, 0, 90)
    cmd.execute()
    assert int(pdf.pages[0].obj.get("/Rotate", 0)) == 90

    cmd.undo()
    assert int(pdf.pages[0].obj.get("/Rotate", 0)) == 0


def test_insert_pages_from_file():
    pdf = _make_test_pdf(2)
    # Create a source PDF to insert from
    src = _make_test_pdf(3)
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
        src.save(f.name)
        src_path = f.name

    cmd = InsertPagesFromFileCommand(pdf, src_path, 1)
    cmd.execute()
    assert len(pdf.pages) == 5

    cmd.undo()
    assert len(pdf.pages) == 2

    Path(src_path).unlink()


def test_extract_pages():
    pdf = _make_test_pdf(5)
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
        out_path = f.name

    ExtractPagesCommand.execute(pdf, [0, 2, 4], out_path)

    extracted = pikepdf.open(out_path)
    assert len(extracted.pages) == 3
    extracted.close()
    Path(out_path).unlink()


# -- Save --

def test_save_full():
    pdf = _make_test_pdf(2)
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
        path = f.name
    pdf.save(path)

    result = save_full(pdf, path)
    assert result.success
    assert Path(path).exists()
    Path(path).unlink()


def test_save_as():
    pdf = _make_test_pdf(2)
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
        path = f.name

    result = save_as(pdf, path)
    assert result.success
    assert Path(path).exists()

    # Verify the saved file is valid
    saved = pikepdf.open(path)
    assert len(saved.pages) == 2
    saved.close()
    Path(path).unlink()


def test_save_incremental():
    pdf = _make_test_pdf(1)
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
        path = f.name
    pdf.save(path)

    # Re-open for incremental save
    pdf2 = pikepdf.open(path, allow_overwriting_input=True)
    result = save_incremental(pdf2, path)
    assert result.success
    pdf2.close()
    Path(path).unlink()


# -- History integration --

def test_full_edit_workflow():
    """Simulate a real editing session: add annotations, delete page, undo all."""
    pdf = _make_test_pdf(3)
    history = EditHistory()

    # Add a sticky note
    data1 = AnnotationData(annot_type=AnnotationType.STICKY_NOTE, page_index=0, rect=(100, 700, 124, 724), contents="Note 1")
    history.execute(AddAnnotationCommand(pdf, data1))

    # Add a rectangle
    data2 = AnnotationData(annot_type=AnnotationType.SQUARE, page_index=1, rect=(50, 50, 200, 200))
    history.execute(AddAnnotationCommand(pdf, data2))

    # Delete page 2 (index 2)
    history.execute(DeletePageCommand(pdf, 2))
    assert len(pdf.pages) == 2

    # Undo delete
    history.undo()
    assert len(pdf.pages) == 3

    # Undo rectangle
    history.undo()
    assert len(pdf.pages[1].obj.get("/Annots", [])) == 0

    # Undo sticky note
    history.undo()
    assert len(pdf.pages[0].obj.get("/Annots", [])) == 0

    # Redo everything
    history.redo()  # sticky note
    history.redo()  # rectangle
    history.redo()  # delete page
    assert len(pdf.pages) == 2
    assert len(pdf.pages[0].obj["/Annots"]) == 1
