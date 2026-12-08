"""Bounded, offline source preview extraction for the local GUI."""
from __future__ import annotations

from io import BytesIO, TextIOWrapper
from typing import Any

MAX_PRIMITIVES = 2_000
MAX_PAGES = 500


def build_preview(data: bytes, filename: str, page_number: int, region: dict[str, float] | None) -> dict[str, Any]:
    suffix = filename.lower().rsplit(".", 1)[-1] if "." in filename else ""
    if suffix == "pdf":
        try:
            return _pdf_preview(data, page_number, region)
        except Exception as exc:
            raise ValueError("PDF не прошёл bounded preview-проверку") from exc
    if suffix == "dxf":
        if page_number != 1:
            raise ValueError("DXF не имеет страниц; выберите страницу 1")
        try:
            return _dxf_preview(data, region)
        except Exception as exc:
            if isinstance(exc, ValueError):
                raise
            raise ValueError("DXF не прошёл bounded preview-проверку") from exc
    raise ValueError("Поддерживаются только PDF и DXF; DWG и сканированные форматы не поддержаны")


def _clip(value: float, lower: float, upper: float) -> float:
    return max(lower, min(upper, float(value)))


def _region(page_width: float, page_height: float, region: dict[str, float] | None) -> tuple[float, float, float, float]:
    if not region:
        return (0.0, 0.0, page_width, page_height)
    x, y = float(region.get("x", 0)), float(region.get("y", 0))
    w, h = float(region.get("w", 0)), float(region.get("h", 0))
    if w <= 0 or h <= 0:
        raise ValueError("Область preview должна иметь положительные width/height")
    left, top = _clip(x, 0, page_width), _clip(y, 0, page_height)
    right, bottom = _clip(x + w, 0, page_width), _clip(y + h, 0, page_height)
    if right <= left or bottom <= top:
        raise ValueError("Область preview находится вне страницы")
    return left, top, right, bottom


def _pdf_preview(data: bytes, page_number: int, region: dict[str, float] | None) -> dict[str, Any]:
    import pdfplumber
    if page_number < 1 or page_number > MAX_PAGES:
        raise ValueError("Номер PDF страницы вне bounded диапазона")
    with pdfplumber.open(BytesIO(data)) as pdf:
        if page_number > len(pdf.pages):
            raise ValueError("Такой страницы нет в PDF")
        page = pdf.pages[page_number - 1]
        if page.rotation not in (0, None):
            raise ValueError("PDF с rotation != 0 пока не поддержан")
        left, top, right, bottom = _region(page.width, page.height, region)
        source = page.crop((left, top, right, bottom)) if region else page
        primitives: list[dict[str, Any]] = []
        for item in source.rects[:MAX_PRIMITIVES]:
            primitives.append({"kind": "rect", "x": item["x0"] - left, "y": item["top"] - top, "w": item["x1"] - item["x0"], "h": item["bottom"] - item["top"]})
        for item in source.lines[: max(0, MAX_PRIMITIVES - len(primitives))]:
            # x0/x1 and top/bottom are only the bounding box. ``pts`` keeps
            # the paired endpoints and is already in pdfplumber's top-left frame.
            (x1, y1), (x2, y2) = item["pts"]
            # Cropping clips the PDF object's bbox, not its paired endpoints.
            # Intersect the actual parametric segment with both coordinate slabs.
            lo, hi = 0., 1.
            dx, dy = x2-x1, y2-y1
            for start, delta, lower, upper in ((x1, dx, left, right), (y1, dy, top, bottom)):
                if delta == 0:
                    if not lower <= start <= upper:
                        hi = -1.
                else:
                    a, b = sorted(((lower-start)/delta, (upper-start)/delta))
                    lo, hi = max(lo, a), min(hi, b)
            if lo <= hi:
                primitives.append({"kind":"line", "x1":x1+lo*dx-left, "y1":y1+lo*dy-top,
                                   "x2":x1+hi*dx-left, "y2":y1+hi*dy-top})
        return {"format": "pdf", "page": page_number, "source_frame": "pdf-page-top-left-points", "width": right - left, "height": bottom - top, "region": {"x": left, "y": top, "w": right - left, "h": bottom - top}, "primitives": primitives, "truncated": len(source.rects) + len(source.lines) >= MAX_PRIMITIVES}


def _dxf_preview(data: bytes, region: dict[str, float] | None) -> dict[str, Any]:
    import ezdxf
    try:
        doc = ezdxf.read(TextIOWrapper(BytesIO(data), encoding="utf-8", errors="strict"))
    except Exception as exc:
        raise ValueError("DXF не прошёл проверку чтения") from exc
    entities = list(doc.modelspace())
    if len(entities) > MAX_PRIMITIVES:
        raise ValueError("DXF содержит больше 2000 примитивов")
    raw: list[dict[str, Any]] = []
    for entity in entities:
        if entity.dxftype() == "LINE":
            raw.append({"kind": "line", "x1": float(entity.dxf.start.x), "y1": float(entity.dxf.start.y), "x2": float(entity.dxf.end.x), "y2": float(entity.dxf.end.y)})
        elif entity.dxftype() == "LWPOLYLINE":
            points = list(entity.get_points("xy"))
            raw.extend({"kind": "line", "x1": float(a[0]), "y1": float(a[1]), "x2": float(b[0]), "y2": float(b[1])} for a, b in zip(points, points[1:]))
        elif entity.dxftype() == "CIRCLE":
            raw.append({"kind": "circle", "cx": float(entity.dxf.center.x), "cy": float(entity.dxf.center.y), "r": float(entity.dxf.radius)})
    if not raw:
        raise ValueError("DXF не содержит поддержанных LINE/LWPOLYLINE/CIRCLE")
    xs = [p[k] for p in raw for k in ("x1", "x2") if k in p] + [p["cx"] - p["r"] for p in raw if p["kind"] == "circle"] + [p["cx"] + p["r"] for p in raw if p["kind"] == "circle"]
    ys = [p[k] for p in raw for k in ("y1", "y2") if k in p] + [p["cy"] - p["r"] for p in raw if p["kind"] == "circle"] + [p["cy"] + p["r"] for p in raw if p["kind"] == "circle"]
    min_x, max_x, min_y, max_y = min(xs), max(xs), min(ys), max(ys)
    left, top, right, bottom = _region(max_x - min_x, max_y - min_y, region)
    for primitive in raw:
        for key in ('x1','x2','cx'):
            if key in primitive: primitive[key] -= left + min_x
        for key in ('y1','y2','cy'):
            if key in primitive: primitive[key] -= top + min_y
    # DXF coordinates are preserved relative to the source-native bounding frame.
    return {"format": "dxf", "page": 1, "source_frame": "dxf-modelspace-native", "width": right - left, "height": bottom - top, "region": {"x": left + min_x, "y": top + min_y, "w": right - left, "h": bottom - top}, "primitives": raw, "truncated": False}
