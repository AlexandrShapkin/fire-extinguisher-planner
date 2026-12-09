"""Bounded source preview adapter for the local GUI.

The GUI consumes the same source identity and raw-geometry adapters as the
review pipeline.  This module only serializes a bounded display projection;
it never turns a proposed shape into a reviewed room.
"""
from __future__ import annotations

import base64
from io import BytesIO
import math
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
from typing import Any

from fire_planner.cad.diagnostics import CadFailure
from fire_planner.cad.probe import SourceFormat, probe
from fire_planner.cad.dxf_reader import read_dxf
from fire_planner.geometry.block_flatten import flatten_inserts
from fire_planner.geometry.pdf_primitives import extract_pdf_primitives
from fire_planner.geometry.raw_types import (
    RawArc, RawBoundaryLoop, RawCircle, RawFlattenedCurve, RawImageRef,
    RawPolyline, RawSegment, RawTextAnchor, bounding_box,
)
from fire_planner.pdf.reader import inspect_pdf

MAX_PAGES = 100
MAX_PRIMITIVES = 20_000
MAX_VERTICES = 200_000
MAX_RENDER_PIXELS = 4_000_000
MAX_RENDER_BYTES = 4 * 1024 * 1024
MAX_PDF_BYTES = 50_000_000
MAX_PREVIEW_RESULT_BYTES = 12 * 1024 * 1024
PREVIEW_WORKER_TIMEOUT_SECONDS = 45.0


def _worker_argv(source_path: Path, result_path: Path, filename: str,
                 page_number: int, region: dict[str, float] | None) -> list[str]:
    arguments = [str(source_path), str(result_path), filename, str(page_number),
                 json.dumps(region, ensure_ascii=False, separators=(",", ":"))]
    if getattr(sys, "frozen", False):
        return [sys.executable, "--preview-worker", *arguments]
    return [sys.executable, "-m", "fire_planner.local.preview_worker", *arguments]


def build_preview(data: bytes, filename: str, page_number: int,
                  region: dict[str, float] | None) -> dict[str, Any]:
    """Run the complete preview in a killable child process.

    The source is copied to a private, server-owned snapshot before the child
    starts.  The child writes a bounded result file; no partial result is
    published on timeout, parse failure, or invalid output.
    """
    if not data:
        raise ValueError("Исходник пуст")
    if region is not None and (not isinstance(region, dict) or set(region) != {"x","y","w","h"}
            or any(type(n) not in (int, float) or not -1e15 <= n <= 1e15 for n in region.values())
            or min(region["w"], region["h"]) <= 0):
        raise ValueError("Недопустимые координаты области preview")
    with tempfile.TemporaryDirectory(prefix="fire_planner_preview_") as temp:
        path = Path(temp) / "source"
        path.write_bytes(data)
        result_path = Path(temp) / "result.json"
        argv = _worker_argv(path, result_path, Path(filename).name, page_number, region)
        try:
            proc = subprocess.Popen(
                argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, start_new_session=(os.name != "nt"),
                env=os.environ.copy(),
            )
        except OSError as exc:
            raise ValueError("Preview worker не удалось запустить") from exc
        try:
            proc.communicate(timeout=PREVIEW_WORKER_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired as exc:
            try:
                if os.name != "nt":
                    os.killpg(proc.pid, signal.SIGKILL)
                else:
                    proc.kill()
            except (ProcessLookupError, PermissionError, OSError):
                pass
            try:
                proc.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                pass
            raise ValueError("Preview превысил ограничение времени 45 с") from exc
        if proc.returncode != 0:
            message = "Preview worker завершился с ошибкой"
            if result_path.is_file():
                try:
                    with result_path.open("rb") as result_file:
                        error_data = result_file.read(MAX_PREVIEW_RESULT_BYTES + 1)
                    if len(error_data) > MAX_PREVIEW_RESULT_BYTES:
                        raise ValueError("oversize")
                    error = json.loads(error_data)
                    if (isinstance(error, dict) and isinstance(error.get("error"), dict)
                            and isinstance(error["error"].get("message"), str)):
                        message = error["error"]["message"][:500]
                except (OSError, ValueError, RecursionError):
                    pass
            raise ValueError(message)
        if not result_path.is_file():
            raise ValueError("Preview worker не вернул результат")
        try:
            with result_path.open("rb") as stream:
                encoded = stream.read(MAX_PREVIEW_RESULT_BYTES + 1)
        except OSError as exc:
            raise ValueError("Результат preview недоступен") from exc
        if not encoded or len(encoded) > MAX_PREVIEW_RESULT_BYTES:
            raise ValueError("Результат preview превышает ограничение")
        try:
            result = json.loads(encoded.decode("utf-8"))
        except (ValueError, RecursionError) as exc:
            raise ValueError("Результат preview повреждён") from exc
        required = {"format", "page", "source_frame", "coordinate_system", "width",
                    "height", "region", "primitives", "omissions", "truncated",
                    "source_sha256"}
        optional = {"raster_data_uri", "raster_width", "raster_height", "rotation"}
        if (not isinstance(result, dict) or not required.issubset(result)
                or set(result) - required - optional):
            raise ValueError("Результат preview имеет недопустимую форму")
        identity = probe(path)
        if result["source_sha256"] != identity.fingerprint.sha256:
            raise ValueError("Результат preview относится к другому исходнику")
        _validate_result(result, identity.format.value, page_number, region)
        return result


def _validate_result(p, fmt, page, requested):
    def require(ok):
        if not ok:
            raise ValueError("Результат preview имеет недопустимое содержимое")

    def number(n):
        return type(n) in (float, int) and -1e15 <= n <= 1e15

    def text(s):
        return isinstance(s, str) and len(s) <= 8192

    require(fmt in ("pdf", "dxf") and p["format"] == fmt)
    require(type(p["page"]) is int and p["page"] == page and
            1 <= page <= (MAX_PAGES if fmt == "pdf" else 1))
    require(p["source_frame"] == ("pdf-page-y-up" if fmt == "pdf" else "dxf-modelspace-native")
            and p["coordinate_system"] == "top-left-display" and p["truncated"] is False)
    region = p["region"]
    require(isinstance(region, dict) and set(region) == {"x", "y", "w", "h"}
            and all(number(n) for n in region.values()))
    for dim, key in (("width", "w"), ("height", "h")):
        require(number(p[dim]) and 0 < p[dim] == region[key])
    require(requested is None or region == requested)
    if fmt == "pdf":
        require(region["x"] >= 0 and region["y"] >= 0)
        require(requested is not None or (region["x"], region["y"]) == (0, 0))
        require(type(p.get("rotation")) is int and p["rotation"] in (0, 90, 180, 270))
        w, h = p.get("raster_width"), p.get("raster_height")
        require(type(w) is int and type(h) is int and w > 0 and h > 0 and w*h <= MAX_RENDER_PIXELS)
        uri, prefix = p.get("raster_data_uri"), "data:image/png;base64,"
        require(isinstance(uri, str) and uri.startswith(prefix)
                and len(uri)-len(prefix) <= 4*((MAX_RENDER_BYTES+2)//3))
        raster = base64.b64decode(uri[len(prefix):], validate=True)
        require(len(raster) <= MAX_RENDER_BYTES and raster.startswith(b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR")
                and int.from_bytes(raster[16:20], "big") == w and int.from_bytes(raster[20:24], "big") == h
                and raster.endswith(b"\0\0\0\0IEND\xaeB`\x82"))
    else:
        require(not {"rotation", "raster_width", "raster_height", "raster_data_uri"}.intersection(p))
    require(isinstance(p["primitives"], list) and len(p["primitives"]) <= MAX_PRIMITIVES)
    vertices = 0
    fields = {"line": ("x1","y1","x2","y2"), "circle": ("cx","cy","r"),
              "rect": ("x","y","w","h"), "text": ("x","y")}
    for item in p["primitives"]:
        require(isinstance(item, dict) and isinstance(item.get("kind"), str))
        kind = item["kind"]
        if kind == "polyline":
            require(set(item) <= {"kind","closed","points","approximate"} and type(item.get("closed")) is bool
                    and type(item.get("approximate", False)) is bool and isinstance(item.get("points"), list))
            vertices += len(item["points"])
            require(2 <= len(item["points"]) and vertices <= MAX_VERTICES)
            require(all(isinstance(pt, list) and len(pt) == 2 and all(number(n) for n in pt) for pt in item["points"]))
        else:
            require(kind in fields and set(item) == {"kind", *fields[kind], *({"text"} if kind == "text" else ())})
            require(all(number(item[key]) for key in fields[kind]))
            require(kind != "circle" or item["r"] > 0)
            require(kind != "rect" or min(item["w"], item["h"]) >= 0)
            require(kind != "text" or text(item["text"]))
    require(isinstance(p["omissions"], list) and len(p["omissions"]) <= MAX_PRIMITIVES)
    for item in p["omissions"]:
        require(isinstance(item, dict))
        if set(item) == {"kind", "count", "reason"}:
            require(text(item["kind"]) and item["kind"] and text(item["reason"]) and item["reason"]
                    and type(item["count"]) is int and 0 < item["count"] <= 2**31-1)
        else:
            require(set(item) == {"code", "severity", "message"} and all(text(s) and s for s in item.values())
                    and item["severity"] in ("INFO","WARNING","BLOCKING"))


def _build_preview_in_process(data: bytes, filename: str, page_number: int,
                              region: dict[str, float] | None) -> dict[str, Any]:
    if len(data) > MAX_PDF_BYTES:
        raise ValueError("Исходник превышает ограничение 50 МБ")
    with tempfile.TemporaryDirectory(prefix="fire_planner_preview_worker_") as temp:
        path = Path(temp) / Path(filename).name
        path.write_bytes(data)
        identity = probe(path)
        if identity.format is SourceFormat.PDF:
            result = _pdf_preview(path, identity, page_number, region)
            result["source_sha256"] = identity.fingerprint.sha256
            return result
        if identity.format is SourceFormat.DXF:
            if page_number != 1:
                raise ValueError("DXF не имеет страниц; выберите страницу 1")
            result = _dxf_preview(path, identity, region)
            result["source_sha256"] = identity.fingerprint.sha256
            return result
        if identity.format is SourceFormat.DWG:
            raise ValueError("DWG распознан, но конвертация не выполняется; выберите DXF/PDF")
        raise ValueError("Формат исходника не распознан; поддерживаются PDF и DXF")


def _region(page_width: float, page_height: float,
            region: dict[str, float] | None) -> tuple[float, float, float, float]:
    if region is None:
        return (0.0, 0.0, page_width, page_height)
    try:
        x, y = float(region.get("x", 0)), float(region.get("y", 0))
        w, h = float(region.get("w", 0)), float(region.get("h", 0))
    except (AttributeError, TypeError, ValueError):
        raise ValueError("Введите все четыре координаты области: ширина и высота положительны, начало PDF неотрицательно") from None
    if not all(math.isfinite(value) for value in (x, y, w, h)) or w <= 0 or h <= 0:
        raise ValueError("Область preview должна иметь положительные width/height")
    left, top, right, bottom = x, y, x + w, y + h
    if (set(region) != {"x","y","w","h"} or left < 0 or top < 0
            or right > page_width or bottom > page_height):
        raise ValueError("Область preview находится вне страницы")
    return left, top, right, bottom


def _source_id(identity: Any, sheet_ref: str):
    from fire_planner.geometry.raw_types import SourceId
    return SourceId(identity.format, identity.fingerprint.sha256, sheet_ref)


def _raw_display(primitive: Any, *, left: float, top: float, width: float,
                 height: float, y_up: bool) -> list[dict[str, Any]]:
    def point(value: tuple[float, float]) -> list[float]:
        x, y = value
        return [x - left, (top + height - y) if y_up else y - top]

    if isinstance(primitive, RawSegment):
        a, b = point(primitive.start), point(primitive.end)
        return [{"kind": "line", "x1": a[0], "y1": a[1], "x2": b[0], "y2": b[1]}]
    if isinstance(primitive, RawBoundaryLoop):
        points = [point(item) for item in primitive.points]
        return [{"kind": "polyline", "points": points, "closed": True}]
    if isinstance(primitive, (RawPolyline, RawFlattenedCurve)):
        return [{"kind": "polyline", "points": [point(item) for item in primitive.points],
                 "closed": bool(getattr(primitive, "closed", False))}]
    if isinstance(primitive, RawCircle):
        center = point(primitive.center)
        return [{"kind": "circle", "cx": center[0], "cy": center[1],
                 "r": primitive.radius}]
    if isinstance(primitive, RawArc):
        points = []
        span = primitive.end_angle_deg - primitive.start_angle_deg
        steps = min(128, max(8, math.ceil(abs(span) / 10)))
        for index in range(steps + 1):
            angle = math.radians(primitive.start_angle_deg + span * index / steps)
            points.append(point((primitive.center[0] + primitive.radius * math.cos(angle),
                                 primitive.center[1] + primitive.radius * math.sin(angle))))
        return [{"kind": "polyline", "points": points, "closed": False,
                 "approximate": True}]
    if isinstance(primitive, RawTextAnchor):
        x, y = point(primitive.bbox[:2])
        return [{"kind": "text", "x": x, "y": y, "text": primitive.text}]
    if isinstance(primitive, RawImageRef):
        x0, y0, x1, y1 = primitive.bbox
        a, b = point((x0, y0)), point((x1, y1))
        return [{"kind": "rect", "x": min(a[0], b[0]), "y": min(a[1], b[1]),
                 "w": abs(b[0] - a[0]), "h": abs(b[1] - a[1])}]
    return []


def _serialize_result(result: Any, *, left: float, top: float, width: float,
                      height: float, y_up: bool) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    primitives: list[dict[str, Any]] = []
    for primitive in result.primitives:
        if isinstance(primitive, RawSegment):
            x1, y1 = primitive.start
            x2, y2 = primitive.end
            dx, dy = x2 - x1, y2 - y1
            lo, hi = 0.0, 1.0
            for value, delta, low, high in (
                (x1, dx, left, left + width),
                (y1, dy, top, top + height),
            ):
                if delta == 0:
                    if value < low or value > high:
                        lo, hi = 1.0, 0.0
                        break
                else:
                    a, b = sorted(((low - value) / delta, (high - value) / delta))
                    lo, hi = max(lo, a), min(hi, b)
            if lo > hi:
                continue
            primitive = RawSegment(
                (x1 + lo * dx, y1 + lo * dy),
                (x1 + hi * dx, y1 + hi * dy),
                primitive.provenance,
            )
        primitives.extend(_raw_display(primitive, left=left, top=top, width=width,
                                       height=height, y_up=y_up))
    if len(primitives) > MAX_PRIMITIVES:
        raise ValueError("Геометрия превышает ограничение preview: 20000 примитивов")
    vertices = sum(len(item.get("points", ())) for item in primitives)
    if vertices > MAX_VERTICES:
        raise ValueError("Геометрия превышает ограничение preview: 200000 вершин")
    omissions = [item.to_dict() for item in result.omissions]
    diagnostics = [{"code": item.code, "severity": item.severity.value,
                    "message": item.message} for item in result.diagnostics]
    return primitives, omissions + diagnostics


def _pdf_preview(path: Path, identity: Any, page_number: int,
                 region: dict[str, float] | None) -> dict[str, Any]:
    # Already inside the single killable preview worker, including when frozen.
    inventory = inspect_pdf(path, max_pages=MAX_PAGES, max_file_bytes=MAX_PDF_BYTES)
    if page_number < 1 or page_number > len(inventory.pages):
        raise ValueError("Такой страницы нет в PDF")
    page_summary = inventory.pages[page_number - 1]
    if page_summary.rotation != 0:
        raise ValueError(
            f"Поворот страницы PDF {page_summary.rotation}° не поддерживается; "
            "сохраните PDF без поворота страницы"
        )
    left, top, right, bottom = _region(page_summary.width_pdf_units,
                                       page_summary.height_pdf_units, region)
    try:
        import pdfplumber
        import pypdfium2 as pdfium
        with pdfplumber.open(path) as pdf:
            page = pdf.pages[page_number - 1]
            try:
                result = extract_pdf_primitives(
                    page,
                    region_bbox=(left, top, right, bottom),
                    source=_source_id(identity, f"page:{page_number}"),
                )
            except CadFailure as exc:
                result = None
                primitives = []
                omissions = [{"kind": "PDF_VECTOR_EXTRACTION_FAILED",
                              "count": 1, "reason": exc.code}]
            if result is not None:
                primitives, omissions = _serialize_result(
                    result, left=left,
                    top=top,
                    width=right-left, height=bottom-top,
                    y_up=True,
                )
        document = pdfium.PdfDocument(str(path))
        pdf_page = document[page_number - 1]
        page_width, page_height = pdf_page.get_size()
        cropbox = pdf_page.get_cropbox()
        mediabox = pdf_page.get_mediabox()
        if not cropbox or not mediabox:
            raise ValueError("PDF page boxes are unavailable")
        crop_x0, crop_y0, crop_x1, crop_y1 = map(float, cropbox)
        media_x0, media_y0, media_x1, media_y1 = map(float, mediabox)
        effective_x0 = max(crop_x0, media_x0)
        effective_y0 = max(crop_y0, media_y0)
        effective_x1 = min(crop_x1, media_x1)
        effective_y1 = min(crop_y1, media_y1)
        crop_width, crop_height = effective_x1 - effective_x0, effective_y1 - effective_y0
        media_width, media_height = media_x1 - media_x0, media_y1 - media_y0
        if (min(crop_width, crop_height, media_width, media_height) <= 0
                or abs(crop_width - page_width) > 1e-6
                or abs(crop_height - page_height) > 1e-6):
            raise ValueError("PDF renderer effective bounds are unsupported")
        scale = min(1600 / page_width, 1200 / page_height, 4.0)
        pixels = max(1, math.ceil(page_width * scale)) * max(1, math.ceil(page_height * scale))
        if pixels > MAX_RENDER_PIXELS:
            scale = math.sqrt(MAX_RENDER_PIXELS / (page_width * page_height))
        bitmap = pdf_page.render(scale=scale, rotation=0, fill_color=(255, 255, 255, 255))
        rendered = bitmap.to_pil().convert("RGB")
        # PDFium rounds each bitmap edge outward; using round() here rejects
        # legitimate fractional CropBox dimensions at half-pixel boundaries.
        expected = (math.ceil(crop_width * scale), math.ceil(crop_height * scale))
        if rendered.size != expected:
            raise ValueError("PDF renderer returned an unreconcilable CropBox frame")
        from PIL import Image
        media_size = (round(media_width * scale), round(media_height * scale))
        if (media_size[0] <= 0 or media_size[1] <= 0
                or media_size[0] * media_size[1] > MAX_RENDER_PIXELS):
            raise ValueError("PDF MediaBox exceeds raster preview limits")
        image = Image.new("RGB", media_size, (255, 255, 255))
        image.paste(rendered, (round((effective_x0 - media_x0) * scale),
                               round((media_y1 - effective_y1) * scale)))
        # ``region`` is relative to the MediaBox, as are the source
        # primitives.  Do not subtract the MediaBox origin a second time.
        crop = (round(left * scale), round((media_height - bottom) * scale),
                round(right * scale), round((media_height - top) * scale))
        image = image.crop(crop)
        output = BytesIO()
        image.save(output, format="PNG", optimize=True)
        raster = output.getvalue()
        if len(raster) > MAX_RENDER_BYTES:
            raise ValueError("Растровый preview превышает ограничение 4 МБ")
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("PDF preview не удалось безопасно отобразить") from exc
    width, height = (region["w"], region["h"]) if region is not None else (right-left, bottom-top)
    return {
        "format": "pdf", "page": page_number,
        "source_frame": "pdf-page-y-up",
        "coordinate_system": "top-left-display",
        "width": width, "height": height,
        "region": {"x": left, "y": top, "w": width, "h": height},
        "primitives": primitives, "omissions": omissions, "truncated": False,
        "raster_data_uri": "data:image/png;base64," + base64.b64encode(raster).decode("ascii"),
        "raster_width": image.width, "raster_height": image.height,
        "rotation": page_summary.rotation,
    }


def _dxf_preview(path: Path, identity: Any,
                 region: dict[str, float] | None) -> dict[str, Any]:
    document = read_dxf(path)
    source = _source_id(identity, "Model")
    result = flatten_inserts(document, layout_name="Model", source=source, max_depth=8)
    if not result.primitives:
        raise ValueError("DXF не содержит отображаемой геометрии")
    boxes = [bounding_box(item) for item in result.primitives]
    min_x, min_y = min(box[0] for box in boxes), min(box[1] for box in boxes)
    max_x, max_y = max(box[2] for box in boxes), max(box[3] for box in boxes)
    left, top, width, height = min_x, min_y, max_x-min_x, max_y-min_y
    if region is not None:
        relative = {**region, "x": region["x"]-min_x, "y": region["y"]-min_y}
        _region(width, height, relative)
        left, top, width, height = (region[k] for k in ("x", "y", "w", "h"))
    primitives, omissions = _serialize_result(
        result, left=left, top=top, width=width, height=height,
        y_up=True,
    )
    return {
        "format": "dxf", "page": 1, "source_frame": "dxf-modelspace-native",
        "coordinate_system": "top-left-display", "width": width,
        "height": height,
        "region": {"x": left, "y": top, "w": width, "h": height},
        "primitives": primitives, "omissions": omissions, "truncated": False,
    }
