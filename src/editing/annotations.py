"""Annotation data models and pikepdf annotation helpers."""
from __future__ import annotations

import datetime
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Any

import pikepdf


class AnnotationType(Enum):
    STICKY_NOTE = auto()
    FREE_TEXT = auto()
    HIGHLIGHT = auto()
    UNDERLINE = auto()
    STRIKETHROUGH = auto()
    INK = auto()       # freehand
    SQUARE = auto()    # rectangle
    CIRCLE = auto()
    LINE = auto()
    ARROW = auto()
    STAMP = auto()     # image stamp


@dataclass
class Color:
    r: float = 1.0  # 0.0-1.0
    g: float = 1.0
    b: float = 0.0

    def to_pdf_array(self) -> list[float]:
        return [self.r, self.g, self.b]


@dataclass
class AnnotationData:
    """Platform-independent annotation data."""

    annot_type: AnnotationType
    page_index: int
    rect: tuple[float, float, float, float]  # (x1, y1, x2, y2) in PDF points
    color: Color = field(default_factory=Color)
    border_width: float = 1.0
    opacity: float = 1.0
    contents: str = ""  # text content for sticky notes / free text
    # For ink annotations: list of point lists [(x,y), ...]
    ink_paths: list[list[tuple[float, float]]] = field(default_factory=list)
    # For line/arrow: start and end points
    line_start: tuple[float, float] = (0, 0)
    line_end: tuple[float, float] = (0, 0)
    # For stamps: image path
    image_path: str = ""
    # For text markup: quad points [(x1,y1,x2,y2,x3,y3,x4,y4), ...]
    quad_points: list[tuple[float, ...]] = field(default_factory=list)
    # Font size for free text
    font_size: float = 12.0
    # Fill color for shapes
    fill_color: Color | None = None


def create_annotation(pdf: pikepdf.Pdf, page_index: int, data: AnnotationData) -> pikepdf.Dictionary:
    """Create a pikepdf annotation dictionary from AnnotationData."""
    page = pdf.pages[page_index]
    rect = pikepdf.Array([data.rect[0], data.rect[1], data.rect[2], data.rect[3]])
    now = datetime.datetime.now(datetime.timezone.utc).strftime("D:%Y%m%d%H%M%S+00'00'")

    annot = pikepdf.Dictionary(
        Type=pikepdf.Name.Annot,
        Rect=rect,
        C=pikepdf.Array(data.color.to_pdf_array()),
        CA=data.opacity,
        M=pikepdf.String(now),
        F=4,  # Print flag
    )

    if data.contents:
        annot[pikepdf.Name.Contents] = pikepdf.String(data.contents)

    match data.annot_type:
        case AnnotationType.STICKY_NOTE:
            annot[pikepdf.Name.Subtype] = pikepdf.Name.Text
            annot[pikepdf.Name.Name] = pikepdf.Name.Comment

        case AnnotationType.FREE_TEXT:
            annot[pikepdf.Name.Subtype] = pikepdf.Name.FreeText
            annot[pikepdf.Name.DA] = pikepdf.String(
                f"/Helv {data.font_size} Tf {data.color.r} {data.color.g} {data.color.b} rg"
            )

        case AnnotationType.HIGHLIGHT:
            annot[pikepdf.Name.Subtype] = pikepdf.Name.Highlight
            if data.quad_points:
                annot[pikepdf.Name.QuadPoints] = pikepdf.Array(
                    [v for qp in data.quad_points for v in qp]
                )

        case AnnotationType.UNDERLINE:
            annot[pikepdf.Name.Subtype] = pikepdf.Name.Underline
            if data.quad_points:
                annot[pikepdf.Name.QuadPoints] = pikepdf.Array(
                    [v for qp in data.quad_points for v in qp]
                )

        case AnnotationType.STRIKETHROUGH:
            annot[pikepdf.Name.Subtype] = pikepdf.Name.StrikeOut
            if data.quad_points:
                annot[pikepdf.Name.QuadPoints] = pikepdf.Array(
                    [v for qp in data.quad_points for v in qp]
                )

        case AnnotationType.INK:
            annot[pikepdf.Name.Subtype] = pikepdf.Name.Ink
            ink_list = []
            for path in data.ink_paths:
                points = pikepdf.Array([v for pt in path for v in pt])
                ink_list.append(points)
            annot[pikepdf.Name.InkList] = pikepdf.Array(ink_list)
            annot[pikepdf.Name.BS] = pikepdf.Dictionary(
                W=data.border_width, S=pikepdf.Name.S
            )

        case AnnotationType.SQUARE:
            annot[pikepdf.Name.Subtype] = pikepdf.Name.Square
            annot[pikepdf.Name.BS] = pikepdf.Dictionary(
                W=data.border_width, S=pikepdf.Name.S
            )
            if data.fill_color:
                annot[pikepdf.Name.IC] = pikepdf.Array(data.fill_color.to_pdf_array())

        case AnnotationType.CIRCLE:
            annot[pikepdf.Name.Subtype] = pikepdf.Name.Circle
            annot[pikepdf.Name.BS] = pikepdf.Dictionary(
                W=data.border_width, S=pikepdf.Name.S
            )
            if data.fill_color:
                annot[pikepdf.Name.IC] = pikepdf.Array(data.fill_color.to_pdf_array())

        case AnnotationType.LINE | AnnotationType.ARROW:
            annot[pikepdf.Name.Subtype] = pikepdf.Name.Line
            annot[pikepdf.Name.L] = pikepdf.Array([
                data.line_start[0], data.line_start[1],
                data.line_end[0], data.line_end[1],
            ])
            annot[pikepdf.Name.BS] = pikepdf.Dictionary(
                W=data.border_width, S=pikepdf.Name.S
            )
            if data.annot_type == AnnotationType.ARROW:
                annot[pikepdf.Name.LE] = pikepdf.Array([
                    pikepdf.Name.None_, pikepdf.Name.OpenArrow
                ])

        case AnnotationType.STAMP:
            annot[pikepdf.Name.Subtype] = pikepdf.Name.Stamp
            annot[pikepdf.Name.Name] = pikepdf.Name.Draft

    # Make it an indirect object and add to page
    annot_ref = pdf.make_indirect(annot)
    _add_annot_to_page(page, annot_ref)
    return annot_ref


def remove_annotation(pdf: pikepdf.Pdf, page_index: int, annot_ref: pikepdf.Object) -> None:
    """Remove an annotation from a page."""
    page = pdf.pages[page_index]
    if "/Annots" not in page.obj:
        return
    annots = page.obj["/Annots"]
    new_annots = pikepdf.Array([a for a in annots if a != annot_ref])
    page.obj[pikepdf.Name.Annots] = new_annots


def _add_annot_to_page(page: pikepdf.Page, annot_ref: pikepdf.Object) -> None:
    """Add an annotation reference to a page's /Annots array."""
    page_obj = page.obj
    if "/Annots" not in page_obj:
        page_obj[pikepdf.Name.Annots] = pikepdf.Array()
    page_obj["/Annots"].append(annot_ref)
