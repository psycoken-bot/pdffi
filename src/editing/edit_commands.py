"""Concrete EditCommand implementations for all editing operations."""
from __future__ import annotations

from pathlib import Path

import pikepdf

from src.commands.edit_history import CompoundCommand, EditCommand
from src.editing.annotations import AnnotationData, create_annotation, remove_annotation


# ── Annotation commands ─────────────────────────────────────────────────────

class AddAnnotationCommand(EditCommand):
    """Add an annotation to a page."""

    def __init__(self, pdf: pikepdf.Pdf, data: AnnotationData) -> None:
        self._pdf = pdf
        self._data = data
        self._annot_ref: pikepdf.Object | None = None

    def execute(self) -> None:
        self._annot_ref = create_annotation(self._pdf, self._data.page_index, self._data)

    def undo(self) -> None:
        if self._annot_ref is not None:
            remove_annotation(self._pdf, self._data.page_index, self._annot_ref)
            self._annot_ref = None

    def description(self) -> str:
        return f"Add {self._data.annot_type.name.lower().replace('_', ' ')}"


class RemoveAnnotationCommand(EditCommand):
    """Remove an existing annotation from a page."""

    def __init__(self, pdf: pikepdf.Pdf, page_index: int, annot_ref: pikepdf.Object, data: AnnotationData) -> None:
        self._pdf = pdf
        self._page_index = page_index
        self._annot_ref = annot_ref
        self._data = data

    def execute(self) -> None:
        remove_annotation(self._pdf, self._page_index, self._annot_ref)

    def undo(self) -> None:
        self._annot_ref = create_annotation(self._pdf, self._data.page_index, self._data)

    def description(self) -> str:
        return f"Remove {self._data.annot_type.name.lower().replace('_', ' ')}"


# ── Page management commands ─────────────────────────────────────────────────

class DeletePageCommand(EditCommand):
    """Delete a page from the document."""

    def __init__(self, pdf: pikepdf.Pdf, page_index: int) -> None:
        self._pdf = pdf
        self._page_index = page_index
        self._saved_page: pikepdf.Object | None = None

    def execute(self) -> None:
        # Save the page object before deleting
        self._saved_page = self._pdf.pages[self._page_index].obj
        del self._pdf.pages[self._page_index]

    def undo(self) -> None:
        if self._saved_page is not None:
            self._pdf.pages.insert(self._page_index, pikepdf.Page(self._saved_page))

    def description(self) -> str:
        return f"Delete page {self._page_index + 1}"


class InsertPageCommand(EditCommand):
    """Insert a page at a specific position."""

    def __init__(self, pdf: pikepdf.Pdf, page_index: int, page_obj: pikepdf.Object) -> None:
        self._pdf = pdf
        self._page_index = page_index
        self._page_obj = page_obj

    def execute(self) -> None:
        self._pdf.pages.insert(self._page_index, pikepdf.Page(self._page_obj))

    def undo(self) -> None:
        del self._pdf.pages[self._page_index]

    def description(self) -> str:
        return f"Insert page at position {self._page_index + 1}"


class MovePageCommand(EditCommand):
    """Move a page from one position to another (implemented as delete + insert)."""

    def __init__(self, pdf: pikepdf.Pdf, from_index: int, to_index: int) -> None:
        self._pdf = pdf
        self._from = from_index
        self._to = to_index
        self._saved_page: pikepdf.Object | None = None

    def execute(self) -> None:
        self._saved_page = self._pdf.pages[self._from].obj
        del self._pdf.pages[self._from]
        # Adjust target index if we deleted before it
        insert_at = self._to if self._from > self._to else self._to - 1
        self._pdf.pages.insert(insert_at, pikepdf.Page(self._saved_page))

    def undo(self) -> None:
        if self._saved_page is None:
            return
        # Reverse: figure out where the page ended up and move it back
        insert_at = self._to if self._from > self._to else self._to - 1
        del self._pdf.pages[insert_at]
        self._pdf.pages.insert(self._from, pikepdf.Page(self._saved_page))

    def description(self) -> str:
        return f"Move page {self._from + 1} to position {self._to + 1}"


class DuplicatePageCommand(EditCommand):
    """Duplicate a page."""

    def __init__(self, pdf: pikepdf.Pdf, page_index: int) -> None:
        self._pdf = pdf
        self._page_index = page_index
        self._inserted_index = page_index + 1

    def execute(self) -> None:
        page_obj = self._pdf.pages[self._page_index].obj
        self._pdf.pages.insert(self._inserted_index, pikepdf.Page(page_obj))

    def undo(self) -> None:
        del self._pdf.pages[self._inserted_index]

    def description(self) -> str:
        return f"Duplicate page {self._page_index + 1}"


class RotatePageCommand(EditCommand):
    """Rotate a page by a given angle."""

    def __init__(self, pdf: pikepdf.Pdf, page_index: int, degrees: int) -> None:
        self._pdf = pdf
        self._page_index = page_index
        self._degrees = degrees

    def execute(self) -> None:
        page = self._pdf.pages[self._page_index]
        current = int(page.obj.get("/Rotate", 0))
        page.obj[pikepdf.Name.Rotate] = (current + self._degrees) % 360

    def undo(self) -> None:
        page = self._pdf.pages[self._page_index]
        current = int(page.obj.get("/Rotate", 0))
        page.obj[pikepdf.Name.Rotate] = (current - self._degrees) % 360

    def description(self) -> str:
        return f"Rotate page {self._page_index + 1}"


class InsertPagesFromFileCommand(EditCommand):
    """Insert pages from another PDF file."""

    def __init__(self, pdf: pikepdf.Pdf, source_path: str | Path, insert_at: int) -> None:
        self._pdf = pdf
        self._source_path = Path(source_path)
        self._insert_at = insert_at
        self._inserted_count = 0

    def execute(self) -> None:
        src = pikepdf.open(str(self._source_path))
        self._inserted_count = len(src.pages)
        for i, page in enumerate(src.pages):
            self._pdf.pages.insert(self._insert_at + i, page)

    def undo(self) -> None:
        for _ in range(self._inserted_count):
            del self._pdf.pages[self._insert_at]

    def description(self) -> str:
        return f"Insert {self._inserted_count} pages from {self._source_path.name}"


class ExtractPagesCommand:
    """Extract pages to a new file. Not undoable (creates a new file)."""

    @staticmethod
    def execute(pdf: pikepdf.Pdf, page_indices: list[int], output_path: str | Path) -> None:
        output_path = Path(output_path)
        new_pdf = pikepdf.Pdf.new()
        for idx in page_indices:
            new_pdf.pages.append(pdf.pages[idx])
        new_pdf.save(str(output_path))
