"""Extract pdfplumber page content into the common raw-geometry model.

This adapter reads pdfplumber's top-down ``pts`` and ``top``/``bottom`` fields
(not its bottom-up ``y0``/``y1`` fields). Its single provenance transform
accounts for the page origin and emits coordinates in the common Y-UP frame.
``region_bbox`` is consequently also expressed in that Y-UP frame.

The PDF content stream's clipping paths are not reconstructed: clipped-away
vector content may still be reported.  Region selection here is a bounding-box
filter, not PDF clipping. Curves are omitted page-wide, without region filtering:
command endpoints alone would replace Beziers by chords.
"""
from __future__ import annotations

import math
from typing import Any

from pdfplumber.page import Page

from fire_planner.cad.diagnostics import CadFailure, Diagnostic, Severity
from fire_planner.cad.probe import SourceFormat
from fire_planner.geometry.raw_types import (
    Confidence, ExtractionResult, Omission, Provenance, RawBoundaryLoop,
    RawImageRef, RawPrimitive, RawSegment, RawTextAnchor,
    SourceId, Transform,
)


def _valid_region(region: tuple[float, float, float, float], width: float, height: float) -> None:
    if (len(region) != 4 or not all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v)) for v in region)
            or region[0] >= region[2] or region[1] >= region[3]
            or region[0] < 0 or region[1] < 0 or region[2] > width or region[3] > height):
        raise CadFailure("PDF_REGION_OUT_OF_PAGE", "region_bbox must be finite, ordered, and fully inside the page")


def _inside(bbox: tuple[float, float, float, float], region: tuple[float, float, float, float]) -> bool:
    return not (bbox[2] < region[0] or bbox[0] > region[2] or bbox[3] < region[1] or bbox[1] > region[3])


def extract_pdf_primitives(page: Page, *, region_bbox: tuple[float, float, float, float], source: SourceId) -> ExtractionResult:
    """Extract one page; ``source`` is required because the registered interface lacks identity.

    ``source.format`` must be :class:`SourceFormat.PDF`, and the provenance
    sheet reference is copied from ``source.sheet_ref``.  Page rotation is not
    applied at this stage; rotated pages get an informational diagnostic and DERIVED confidence,
    and callers must choose a matching region.
    """
    if source.format is not SourceFormat.PDF:
        raise ValueError("source.format must be SourceFormat.PDF")
    height, width = float(page.height), float(page.width)
    _valid_region(region_bbox, width, height)
    ox, oy = page.bbox[:2]
    y_flip = Transform(1, 0, 0, -1, -ox, height + oy)
    common = y_flip.apply
    confidence = Confidence.DERIVED if page.rotation else Confidence.EXACT
    objects: list[tuple[str, int, Any]] = []
    objects.extend(("line", index, item) for index, item in enumerate(page.lines))
    objects.extend(("rect", index, item) for index, item in enumerate(page.rects))
    objects.extend(("image", index, item) for index, item in enumerate(page.images))
    objects.extend(("char", index, item) for index, item in enumerate(page.chars))
    primitives: list[RawPrimitive] = []
    outside = 0

    def prov(kind: str, index: int, method: str, item_confidence: Confidence | None = None) -> Provenance:
        return Provenance(source.format, source.sha256, source.sheet_ref, f"{kind}:{index}", None,
                          (y_flip,), method, item_confidence or confidence)

    for kind, index, item in objects:
        # top/bottom and ordered line pts are top-down; y0/y1 are not.
        if kind == "line":
            points = [common(pt) for pt in item["pts"][:2]]
        else:
            points = [common((item["x0"], item["top"])), common((item["x1"], item["bottom"]))]
        xs, ys = zip(*points)
        box = min(xs), min(ys), max(xs), max(ys)
        if not _inside(box, region_bbox):
            outside += 1
            continue
        p = prov(kind, index, f"pdf:{kind}")
        if kind == "line":
            primitives.append(RawSegment(*points, p))
        elif kind == "rect":
            x0, y0, x1, y1 = box
            primitives.append(RawBoundaryLoop(((x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)), False, p))
        elif kind == "image":
            primitives.append(RawImageRef(box, f"image:{index}", p))
        else:
            primitives.append(RawTextAnchor(box, str(item.get("text", "")), p))
    omissions: list[Omission] = []
    if page.curves:
        omissions.append(Omission("PDF_CURVE_UNSUPPORTED", len(page.curves),
                                  "Bezier control paths are not flattened; a chord is not an approximation"))
    if outside:
        omissions.append(Omission("OUTSIDE REGION", outside, "object lies outside the requested plan region"))
    has_geometry = bool(page.lines or page.rects or page.curves or page.images)
    if not page.chars and has_geometry:
        omissions.append(Omission("NO_TEXT_LAYER", 1,
                                  "page has vector content but no extractable text; labels may be outlined"))
    diagnostics: list[Diagnostic] = []
    if page.rotation:
        diagnostics.append(Diagnostic("PDF_PAGE_ROTATED", Severity.INFO,
                                      "Coordinates already rotated by the parser, not re-rotated here; confidence is DERIVED from parser orientation"))
    return ExtractionResult(tuple(primitives), tuple(omissions), tuple(diagnostics))
