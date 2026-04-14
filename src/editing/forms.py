"""AcroForm field detection and form filling."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from enum import Enum, auto

import pikepdf

log = logging.getLogger("pdfeditor.forms")


class FieldType(Enum):
    TEXT = auto()
    CHECKBOX = auto()
    RADIO = auto()
    COMBOBOX = auto()
    LISTBOX = auto()
    BUTTON = auto()
    SIGNATURE = auto()
    UNKNOWN = auto()


@dataclass
class FormField:
    """Represents a single form field."""

    name: str
    field_type: FieldType
    page_index: int
    rect: tuple[float, float, float, float]
    value: str = ""
    options: list[str] | None = None  # for combo/list boxes
    readonly: bool = False


def detect_form_fields(pdf: pikepdf.Pdf) -> list[FormField]:
    """Detect all AcroForm fields in the document."""
    fields = []

    acroform = pdf.Root.get("/AcroForm")
    if acroform is None:
        return fields

    form_fields = acroform.get("/Fields")
    if form_fields is None:
        return fields

    for field_ref in form_fields:
        try:
            _collect_fields(pdf, field_ref, fields)
        except Exception as exc:
            log.debug("Error reading form field: %s", exc)

    log.info("Detected %d form fields", len(fields))
    return fields


def _collect_fields(pdf: pikepdf.Pdf, field_obj, result: list[FormField], parent_name: str = "") -> None:
    """Recursively collect form fields, handling field hierarchies."""
    ft = field_obj.get("/FT")
    kids = field_obj.get("/Kids")

    # Build field name
    partial_name = str(field_obj.get("/T", ""))
    full_name = f"{parent_name}.{partial_name}" if parent_name else partial_name

    if kids and not ft:
        # Non-terminal node: recurse into children
        for kid in kids:
            _collect_fields(pdf, kid, result, full_name)
        return

    if ft is None:
        return

    # Determine field type
    ft_str = str(ft)
    field_type = _classify_field(ft_str, field_obj)

    # Find page index
    page_index = _find_page_index(pdf, field_obj)

    # Get rect
    rect = (0.0, 0.0, 0.0, 0.0)
    if "/Rect" in field_obj:
        r = field_obj["/Rect"]
        rect = (float(r[0]), float(r[1]), float(r[2]), float(r[3]))

    # Get current value
    value = ""
    if "/V" in field_obj:
        v = field_obj["/V"]
        if isinstance(v, pikepdf.Name):
            value = str(v)[1:]  # strip leading /
        else:
            value = str(v)

    # Get options for choice fields
    options = None
    if "/Opt" in field_obj:
        opt = field_obj["/Opt"]
        options = [str(o) for o in opt]

    # Check readonly
    ff = int(field_obj.get("/Ff", 0))
    readonly = bool(ff & 1)

    result.append(FormField(
        name=full_name,
        field_type=field_type,
        page_index=page_index,
        rect=rect,
        value=value,
        options=options,
        readonly=readonly,
    ))


def _classify_field(ft_str: str, field_obj) -> FieldType:
    if "/Tx" in ft_str:
        return FieldType.TEXT
    elif "/Btn" in ft_str:
        ff = int(field_obj.get("/Ff", 0))
        if ff & (1 << 16):  # pushbutton
            return FieldType.BUTTON
        elif ff & (1 << 15):  # radio
            return FieldType.RADIO
        else:
            return FieldType.CHECKBOX
    elif "/Ch" in ft_str:
        ff = int(field_obj.get("/Ff", 0))
        if ff & (1 << 17):  # combo
            return FieldType.COMBOBOX
        else:
            return FieldType.LISTBOX
    elif "/Sig" in ft_str:
        return FieldType.SIGNATURE
    return FieldType.UNKNOWN


def _find_page_index(pdf: pikepdf.Pdf, field_obj) -> int:
    """Find which page a field belongs to."""
    # Check /P key (direct page reference)
    if "/P" in field_obj:
        page_ref = field_obj["/P"]
        for i, page in enumerate(pdf.pages):
            if page.obj.objgen == page_ref.objgen:
                return i

    # Fallback: search all pages for this annotation
    for i, page in enumerate(pdf.pages):
        annots = page.obj.get("/Annots", [])
        for annot in annots:
            try:
                if annot.objgen == field_obj.objgen:
                    return i
            except Exception:
                continue

    return 0


def set_field_value(pdf: pikepdf.Pdf, field_name: str, value: str) -> bool:
    """Set the value of a form field by name."""
    acroform = pdf.Root.get("/AcroForm")
    if acroform is None:
        return False

    fields = acroform.get("/Fields", [])
    for field_ref in fields:
        if _set_field_recursive(field_ref, field_name, value):
            # Set NeedAppearances to regenerate field appearances
            acroform[pikepdf.Name.NeedAppearances] = True
            return True
    return False


def _set_field_recursive(field_obj, target_name: str, value: str, parent_name: str = "") -> bool:
    partial_name = str(field_obj.get("/T", ""))
    full_name = f"{parent_name}.{partial_name}" if parent_name else partial_name

    kids = field_obj.get("/Kids")
    if kids and "/FT" not in field_obj:
        for kid in kids:
            if _set_field_recursive(kid, target_name, value, full_name):
                return True
        return False

    if full_name == target_name:
        ft = str(field_obj.get("/FT", ""))
        if "/Btn" in ft:
            field_obj[pikepdf.Name.V] = pikepdf.Name("/" + value)
            field_obj[pikepdf.Name.AS] = pikepdf.Name("/" + value)
        else:
            field_obj[pikepdf.Name.V] = pikepdf.String(value)
        return True

    return False


def detect_signatures(pdf: pikepdf.Pdf) -> list[FormField]:
    """Detect digital signature fields."""
    return [f for f in detect_form_fields(pdf) if f.field_type == FieldType.SIGNATURE]
