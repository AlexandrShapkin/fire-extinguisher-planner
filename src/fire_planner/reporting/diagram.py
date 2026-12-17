"""Deterministic shared plan diagram for DOCX and PDF appendices."""
from __future__ import annotations

import base64
import io
import math
from typing import Any

from . import ReportError
from .fonts import find_font_path
from .model import ReportModel
from .templates import ENGINEERING_TEMPLATE

_IMAGE_WIDTH = 1600
_LEFT_RIGHT_MARGIN = 48
_MAX_PLOT_HEIGHT = 860
_MAX_SOURCE_PRIMITIVES = 12000


def _need_pillow():
    try:
        from PIL import Image, ImageDraw, ImageFont
        return Image, ImageDraw, ImageFont
    except ImportError as exc:
        raise ReportError("REPORT_DEPENDENCY_MISSING: для графического приложения нужен Pillow") from exc


def _font(size: int, bold: bool = False):
    _, _, ImageFont = _need_pillow()
    path = find_font_path(bold=bold)
    try:
        return ImageFont.truetype(str(path), size=size)
    except OSError as exc:
        raise ReportError("REPORT_FONT_LOAD_FAILED: не удалось загрузить шрифт схемы") from exc


def _decode_raster(uri: Any):
    Image, _, _ = _need_pillow()
    if not isinstance(uri, str) or not uri.startswith("data:image/png;base64,"):
        return None
    try:
        raw = base64.b64decode(uri.split(",", 1)[1], validate=True)
        image = Image.open(io.BytesIO(raw))
        image.load()
        return image.convert("RGBA")
    except Exception:
        return None


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def build_diagram_png(model: ReportModel) -> bytes:
    """Draw the source plan, reviewed rooms, verified routes and OT-N labels."""
    Image, ImageDraw, ImageFont = _need_pillow()
    preview = model.preview
    regular = _font(18)
    small = _font(15)
    bold = _font(20, bold=True)
    label_font = _font(19, bold=True)

    if not isinstance(preview, dict) or not preview.get("region"):
        return _unavailable_png(regular)
    try:
        region = preview["region"]
        rx, ry, rw, rh = (float(region[k]) for k in ("x", "y", "w", "h"))
    except (KeyError, TypeError, ValueError):
        return _unavailable_png(regular)
    if rw <= 0 or rh <= 0:
        return _unavailable_png(regular)

    plot_width = _IMAGE_WIDTH - 2 * _LEFT_RIGHT_MARGIN
    plot_height = plot_width * rh / rw
    if plot_height > _MAX_PLOT_HEIGHT:
        plot_height = _MAX_PLOT_HEIGHT
        plot_width = plot_height * rw / rh
    plot_height = max(240.0, plot_height)
    plot_width = max(320.0, plot_width)
    plot_x = (_IMAGE_WIDTH - plot_width) / 2.0
    plot_y = float(_LEFT_RIGHT_MARGIN)
    legend_top = plot_y + plot_height + 28.0
    note = ENGINEERING_TEMPLATE.diagram_truncated if model.diagram_truncated else ""
    image_height = int(legend_top + (118 if note else 86))
    image = Image.new("RGB", (_IMAGE_WIDTH, image_height), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    draw.rectangle((plot_x, plot_y, plot_x + plot_width, plot_y + plot_height),
                   outline=(150, 166, 160), width=2, fill=(252, 253, 252))

    def disp_to_px(x_display: float, y_display: float) -> tuple[float, float]:
        return (plot_x + (x_display / rw) * plot_width,
                plot_y + (y_display / rh) * plot_height)

    def source_to_disp(x_source: float, y_source: float) -> tuple[float, float]:
        return x_source - rx, (ry + rh) - y_source

    def metric_to_px(x_m: float, y_m: float) -> tuple[float, float]:
        scale = float(model.scale["metres_per_unit"])
        return disp_to_px(*source_to_disp(x_m / scale, y_m / scale))

    raster = _decode_raster(preview.get("raster_data_uri"))
    if raster is not None:
        try:
            raster = raster.resize((max(1, int(round(plot_width))), max(1, int(round(plot_height)))),
                                   Image.Resampling.LANCZOS)
            image.paste(raster, (int(round(plot_x)), int(round(plot_y))), raster)
        except Exception:
            pass

    primitives = preview.get("primitives") if isinstance(preview.get("primitives"), list) else []
    source_color = (61, 111, 163)
    source_text_color = (72, 92, 99)
    truncated = bool(model.diagram_truncated)
    for item in primitives[:_MAX_SOURCE_PRIMITIVES]:
        if not isinstance(item, dict):
            continue
        kind = item.get("kind")
        try:
            if kind == "line":
                a = disp_to_px(float(item["x1"]), float(item["y1"]))
                b = disp_to_px(float(item["x2"]), float(item["y2"]))
                draw.line((*a, *b), fill=source_color, width=2)
            elif kind == "polyline":
                points = [disp_to_px(float(p[0]), float(p[1])) for p in item.get("points", [])]
                if len(points) >= 2:
                    if item.get("closed"):
                        points.append(points[0])
                    draw.line(points, fill=source_color, width=2, joint="curve")
            elif kind == "rect":
                x, y, w, h = (float(item[k]) for k in ("x", "y", "w", "h"))
                a = disp_to_px(x, y)
                b = disp_to_px(x + w, y + h)
                draw.rectangle((min(a[0], b[0]), min(a[1], b[1]),
                                max(a[0], b[0]), max(a[1], b[1])),
                               outline=source_color, width=2)
            elif kind == "circle":
                cx, cy, r = (float(item[k]) for k in ("cx", "cy", "r"))
                a = disp_to_px(cx - r, cy - r)
                b = disp_to_px(cx + r, cy + r)
                draw.ellipse((a[0], a[1], b[0], b[1]), outline=source_color, width=2)
            elif kind == "text":
                text = str(item.get("text") or "").strip()[:80]
                if text:
                    x, y = disp_to_px(float(item["x"]), float(item["y"]))
                    if plot_x <= x <= plot_x + plot_width and plot_y <= y <= plot_y + plot_height:
                        draw.text((x, y), text, fill=source_text_color, font=small)
        except (KeyError, TypeError, ValueError):
            continue
    if len(primitives) > _MAX_SOURCE_PRIMITIVES:
        truncated = True

    # Reviewed room outlines and names from the bound snapshot (not SVG pixels).
    room_color = (46, 107, 94)
    for room in model.rooms:
        if len(room.outline) < 3:
            continue
        pts = []
        for sx, sy in room.outline:
            dx, dy = source_to_disp(sx, sy)
            pts.append(disp_to_px(dx, dy))
        pts.append(pts[0])
        draw.line(pts, fill=room_color, width=2, joint="curve")
        for hole in room.holes:
            if len(hole) >= 3:
                hpts = []
                for sx, sy in hole:
                    dx, dy = source_to_disp(sx, sy)
                    hpts.append(disp_to_px(dx, dy))
                hpts.append(hpts[0])
                draw.line(hpts, fill=room_color, width=1, joint="curve")
        if len(room.label) <= 60:
            cx = sum(p[0] for p in pts[:-1]) / len(pts[:-1])
            cy = sum(p[1] for p in pts[:-1]) / len(pts[:-1])
            cx = _clamp(cx, plot_x + 8, plot_x + plot_width - 90)
            cy = _clamp(cy, plot_y + 8, plot_y + plot_height - 24)
            draw.text((cx, cy), room.label[:40], fill=room_color, font=small)

    # Verified witness segments (bounded) and the critical route.
    segment_color = (217, 122, 108)
    critical_color = (177, 74, 59)
    drawn_segments = 0
    limit = ENGINEERING_TEMPLATE.diagram_segment_limit
    for route in model.witness_routes:
        if route.is_critical:
            continue
        for seg in route.segments:
            if drawn_segments >= limit:
                truncated = True
                break
            a = metric_to_px(seg[0], seg[1])
            b = metric_to_px(seg[2], seg[3])
            draw.line((*a, *b), fill=segment_color, width=2)
            drawn_segments += 1
        if drawn_segments >= limit:
            break
    if model.critical_route is not None:
        for seg in model.critical_route.segments[:limit]:
            a = metric_to_px(seg[0], seg[1])
            b = metric_to_px(seg[2], seg[3])
            draw.line((*a, *b), fill=critical_color, width=4)
        if len(model.critical_route.segments) > limit:
            truncated = True

    for device in model.devices:
        x, y = metric_to_px(device.x_m, device.y_m)
        x = _clamp(x, plot_x + 12, plot_x + plot_width - 12)
        y = _clamp(y, plot_y + 12, plot_y + plot_height - 12)
        draw.ellipse((x - 11, y - 11, x + 11, y + 11),
                     fill=(226, 168, 74), outline=(23, 61, 53), width=3)
        label_w = draw.textlength(device.position, font=label_font)
        lx = _clamp(x + 15, plot_x + 4, plot_x + plot_width - label_w - 4)
        ly = _clamp(y - 24, plot_y + 4, plot_y + plot_height - 24)
        draw.text((lx, ly), device.position, fill=(23, 61, 53), font=label_font)

    # Legend.
    legend_items = (
        ((61, 111, 163), "Исходный план"),
        ((217, 122, 108), "Проверенные сегменты маршрутов"),
        ((177, 74, 59), "Критический маршрут"),
        ((226, 168, 74), "Позиции ОТ-N (экспериментально)"),
    )
    x_cursor = _LEFT_RIGHT_MARGIN
    y_legend = legend_top + 24
    for index, (color, text) in enumerate(legend_items):
        sample_width = 34
        text_width = draw.textlength(text, font=regular)
        item_width = sample_width + 10 + text_width + 32
        if x_cursor + item_width > _IMAGE_WIDTH - _LEFT_RIGHT_MARGIN and index:
            x_cursor = _LEFT_RIGHT_MARGIN
            y_legend += 31
        if index == 3:
            draw.ellipse((x_cursor + 8, y_legend - 8, x_cursor + 26, y_legend + 10),
                         fill=color, outline=(23, 61, 53), width=2)
        else:
            draw.line((x_cursor, y_legend + 2, x_cursor + sample_width, y_legend + 2),
                      fill=color, width=3)
        draw.text((x_cursor + sample_width + 10, y_legend - 11), text,
                  fill=(35, 48, 45), font=regular)
        x_cursor += item_width
    if truncated or note:
        draw.text((_LEFT_RIGHT_MARGIN, image_height - 26),
                  ENGINEERING_TEMPLATE.diagram_truncated, fill=(110, 74, 58), font=small)
    output = io.BytesIO()
    image.save(output, format="PNG", optimize=True)
    data = output.getvalue()
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ReportError("REPORT_DIAGRAM_FAILED: не удалось сформировать PNG-схему")
    return data


def _unavailable_png(font) -> bytes:
    Image, ImageDraw, _ = _need_pillow()
    image = Image.new("RGB", (_IMAGE_WIDTH, 360), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    draw.rectangle((_LEFT_RIGHT_MARGIN, _LEFT_RIGHT_MARGIN,
                    _IMAGE_WIDTH - _LEFT_RIGHT_MARGIN, 360 - _LEFT_RIGHT_MARGIN),
                   outline=(150, 166, 160), width=2)
    draw.text((_LEFT_RIGHT_MARGIN + 24, 150),
              ENGINEERING_TEMPLATE.diagram_unavailable,
              fill=(70, 82, 78), font=font)
    output = io.BytesIO()
    image.save(output, format="PNG", optimize=True)
    return output.getvalue()
