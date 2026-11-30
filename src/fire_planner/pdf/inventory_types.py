"""Observable PDF content, not architectural semantics or physical scale."""
from dataclasses import dataclass
from enum import StrEnum


class PageContentKind(StrEnum):
    VECTOR = "vector"
    RASTER = "raster"
    MIXED = "mixed"
    TEXT_ONLY = "text_only"
    EMPTY = "empty"


def classify_content(vector_objects: int, image_objects: int, text_chars: int) -> PageContentKind:
    if any(type(n) is not int or n < 0 for n in (vector_objects, image_objects, text_chars)):
        raise ValueError("Content counts must be nonnegative integers")
    if vector_objects and image_objects:
        return PageContentKind.MIXED
    if vector_objects:
        return PageContentKind.VECTOR
    if image_objects:
        return PageContentKind.RASTER
    return PageContentKind.TEXT_ONLY if text_chars else PageContentKind.EMPTY


@dataclass(frozen=True)
class PdfPageSummary:
    page_number: int
    width_pdf_units: float
    height_pdf_units: float
    rotation: int
    lines: int
    rectangles: int
    curves: int
    images: int
    text_chars: int
    content_kind: PageContentKind


@dataclass(frozen=True)
class PdfInventory:
    pages: tuple[PdfPageSummary, ...]
    scale_confirmed: bool = False
