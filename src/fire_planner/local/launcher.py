"""Loopback-only launcher for the offline planning workbench."""
from __future__ import annotations

import argparse
import base64
import hashlib
import html
import json
import secrets
import uuid
import threading
import sys
import asyncio
from pathlib import Path
from math import hypot, isfinite

from shapely.geometry import LineString, Polygon
from shapely.errors import GEOSException

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, Field
from .preview import build_preview
from .adapter import confirm, execute as execute_adapter, manual_available
from fire_planner.reporting import ReportError, ReportGateError, ReportLimitError
from fire_planner.reporting.docx import render_docx
from fire_planner.reporting.html import render_html as render_engineering_html
from fire_planner.reporting.model import build_report_model
from fire_planner.reporting.pdf import render_pdf
from fire_planner.geometry.openings import (
    OPENING_KINDS, analyse_opening, opening_blocked_by_wall_or_obstacle,
)
from fire_planner.placement import protected_regions, sample_candidates

APP_VERSION = "gui-v0.1.4"
# The request limit covers JSON/base64 framing; source bytes have their own
# limit below.  It is bounded deliberately rather than tied to a UI widget.
MAX_JSON = 70 * 1024 * 1024
MAX_SOURCE_BYTES = 50_000_000
PREVIEW_TIMEOUT_SECONDS = 45.0
TOPOLOGY_BOUNDARY_TOLERANCE = 1e-6


class ProjectState(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    source_sha256: str | None = None
    source_revision: int = 0
    rooms: list[dict] = Field(default_factory=list)
    walls: list[dict] = Field(default_factory=list)
    doors: list[dict] = Field(default_factory=list)
    obstacles: list[dict] = Field(default_factory=list)
    scale: dict | None = None
    trace_confirmed: bool = False
    profile: str = "experimental"
    settings_revision: int = 0
    result: dict | None = None
    trace_confirmation: dict | None = None
    draft_version: int = 0
    replacement_generation: int = 0
    source_preview: dict | None = None
    source_error: str | None = None
    readiness: dict | None = None


class SourceInput(BaseModel):
    filename: str = Field(min_length=1, max_length=120)
    content: str | None = Field(default=None, max_length=MAX_SOURCE_BYTES)
    content_b64: str | None = Field(default=None, max_length=MAX_SOURCE_BYTES * 4 // 3 + 4)
    page: int = Field(default=1, ge=1, le=500)
    region: dict | None = None
    rotation: int = Field(default=0, ge=0, le=359)


class ScaleInput(BaseModel):
    x1: float
    y1: float
    x2: float
    y2: float
    distance: float = Field(gt=0, le=100_000)
    attested: bool = False
    coordinate_frame: str | None = None


class TraceInput(BaseModel):
    reviewer: str = Field(default="", max_length=120)
    scope: str = Field(default="", max_length=500)
    decisions: dict[str, str] = Field(default_factory=dict)
    confirmed: bool = False
    source_sha256: str = ""
    source_revision: int = Field(default=0, ge=0)
    draft_fingerprint: str = ""


class ObjectInput(BaseModel):
    kind: str = Field(pattern="^(room|wall|door|obstacle)$")
    geometry: dict = Field(default_factory=dict)
    label: str = Field(default="", max_length=120)
    attributes: dict = Field(default_factory=dict)
    object_id: str | None = None
    action: str = Field(default="add", pattern="^(add|update|delete)$")
    draft_version: int = Field(default=0, ge=0)


class ReadinessInput(BaseModel):
    reviewer: str = Field(default="", max_length=120)
    scope: str = Field(default="", max_length=500)
    decisions: dict[str, str] = Field(default_factory=dict)
    source_sha256: str = ""
    source_revision: int = Field(default=0, ge=0)
    draft_fingerprint: str = ""


SOURCE_NATIVE_FRAME = "source-native"


def _preview_region(state) -> tuple[float, float, float, float]:
    preview = state.source_preview
    if not isinstance(preview, dict):
        raise HTTPException(422, "Сначала загрузите исходный план")
    region = preview.get("region")
    if not isinstance(region, dict):
        raise HTTPException(422, "Сначала загрузите исходный план")
    try:
        left, top = float(region["x"]), float(region["y"])
        width, height = float(region["w"]), float(region["h"])
    except (KeyError, TypeError, ValueError):
        raise HTTPException(422, "Некорректная область исходного плана") from None
    if (not all(isfinite(value) for value in (left, top, width, height))
            or width <= 0 or height <= 0):
        raise HTTPException(422, "Некорректная область исходного плана")
    return left, top, width, height


def _legacy_view_to_source(region, x: float, y: float) -> tuple[float, float]:
    left, top, width, height = region
    k = min(936.0 / width, 536.0 / height)
    offset_x = (1000.0 - width * k) / 2.0
    offset_y = (600.0 - height * k) / 2.0
    x_rel = (float(x) - offset_x) / k
    y_rel = (float(y) - offset_y) / k
    return left + x_rel, top + (height - y_rel)


def _check_points(state, pairs):
    region = _preview_region(state)
    left, top, width, height = region
    epsilon = max(width, height) * 1e-9
    right, bottom = left + width, top + height
    for x, y in pairs:
        if (isinstance(x, bool) or isinstance(y, bool) or
                not isinstance(x, (int, float)) or not isinstance(y, (int, float)) or
                not isfinite(x) or not isfinite(y)):
            raise HTTPException(422, "Некорректная геометрия объекта")
        if not (left - epsilon <= x <= right + epsilon and top - epsilon <= y <= bottom + epsilon):
            raise HTTPException(422, "Точка за пределами выбранной области")


def _source_ring(points, label: str):
    if not isinstance(points, list) or len(points) < 3:
        raise HTTPException(422, f"{label}: нужен замкнутый многоугольник")
    if len(points) > 1024:
        raise HTTPException(422, f"{label}: слишком много вершин")
    values = []
    for point in points:
        if (not isinstance(point, (list, tuple)) or len(point) != 2 or
                any(isinstance(v, bool) or not isinstance(v, (int, float)) or not isfinite(v) for v in point)):
            raise HTTPException(422, f"{label}: некорректный многоугольник")
        values.append([float(point[0]), float(point[1])])
    if len(values) > 3 and values[0] == values[-1]:
        values = values[:-1]
    if len(values) < 3 or len({tuple(point) for point in values}) != len(values):
        raise HTTPException(422, f"{label}: нужен замкнутый многоугольник")
    return values


def _validated_polygon(values, holes, label: str) -> Polygon:
    try:
        polygon = Polygon(values, holes)
    except (TypeError, ValueError, IndexError, GEOSException):
        raise HTTPException(422, f"{label}: некорректный многоугольник") from None
    if (not all(isfinite(value) for ring in (values, *holes) for point in ring for value in point)
            or not polygon.is_valid or not polygon.is_simple or polygon.area <= 0):
        raise HTTPException(422, f"{label}: самопересечение или нулевая площадь")
    for hole in holes:
        try:
            hp = Polygon(hole)
            if not hp.is_valid or not hp.is_simple or hp.area <= 0 or not polygon.contains(hp):
                raise HTTPException(422, f"{label}: некорректный многоугольник")
        except (TypeError, ValueError, GEOSException):
            raise HTTPException(422, f"{label}: некорректный многоугольник") from None
    return polygon


def _polygon_from_editor(obj: dict, object_id: str) -> Polygon:
    geometry = obj.get("geometry") or {}
    points = geometry.get("points", geometry.get("shell"))
    label = f"Помещение «{obj.get('label') or object_id}»"
    values = _source_ring(points, label)
    holes = [_source_ring(hole, label + ".hole") for hole in geometry.get("holes", [])]
    return _validated_polygon(values, holes, label)


def _normalize_geometry(state: ProjectState, kind: str, geometry: dict) -> dict:
    if not isinstance(geometry, dict):
        raise HTTPException(422, "Некорректная геометрия объекта")
    region = _preview_region(state)
    native = geometry.get("coordinate_frame") == SOURCE_NATIVE_FRAME
    def convert(x, y):
        if isinstance(x, bool) or isinstance(y, bool) or not isinstance(x, (int, float)) or not isinstance(y, (int, float)):
            raise HTTPException(422, "Некорректная геометрия объекта")
        if not isfinite(x) or not isfinite(y):
            raise HTTPException(422, "Некорректная геометрия объекта")
        return (float(x), float(y)) if native else _legacy_view_to_source(region, x, y)

    if kind == "room":
        raw = geometry.get("points", geometry.get("shell"))
        if raw is not None:
            if not isinstance(raw, list):
                raise HTTPException(422, "Некорректная геометрия объекта")
            points = [list(convert(*point)) for point in raw if isinstance(point, (list, tuple)) and len(point) == 2]
            if len(points) != len(raw):
                raise HTTPException(422, "Некорректная геометрия объекта")
            points = _source_ring(points, "Помещение")
        elif all(key in geometry for key in ("x", "y", "w", "h")):
            try:
                x, y = convert(geometry["x"], geometry["y"])
                X, Y = convert(geometry["x"] + geometry["w"], geometry["y"] + geometry["h"])
            except TypeError:
                raise HTTPException(422, "Некорректная геометрия объекта") from None
            if abs(X - x) <= 0 or abs(Y - y) <= 0:
                raise HTTPException(422, "Некорректная геометрия объекта")
            points = [[min(x, X), min(y, Y)], [max(x, X), min(y, Y)],
                      [max(x, X), max(y, Y)], [min(x, X), max(y, Y)]]
        else:
            raise HTTPException(422, "Некорректная геометрия объекта")
        holes = []
        for hole in geometry.get("holes", []) or []:
            if not isinstance(hole, list):
                raise HTTPException(422, "Некорректная геометрия объекта")
            converted = [list(convert(*point)) for point in hole if isinstance(point, (list, tuple)) and len(point) == 2]
            if len(converted) != len(hole):
                raise HTTPException(422, "Некорректная геометрия объекта")
            holes.append(_source_ring(converted, "Помещение"))
        _check_points(state, [tuple(point) for point in points])
        for hole in holes:
            _check_points(state, [tuple(point) for point in hole])
        _validated_polygon(points, holes, "Помещение")
        return {"points": points, "holes": holes, "coordinate_frame": SOURCE_NATIVE_FRAME}

    if kind in ("wall", "door"):
        try:
            x1, y1 = convert(geometry["x1"], geometry["y1"])
            x2, y2 = convert(geometry["x2"], geometry["y2"])
        except (KeyError, TypeError):
            raise HTTPException(422, "Некорректная геометрия объекта") from None
        if (x1, y1) == (x2, y2):
            raise HTTPException(422, "Некорректная геометрия объекта")
        _check_points(state, [(x1, y1), (x2, y2)])
        return {"x1": x1, "y1": y1, "x2": x2, "y2": y2,
                "coordinate_frame": SOURCE_NATIVE_FRAME}

    if kind == "obstacle":
        raw = geometry.get("points", geometry.get("shell"))
        if raw is not None:
            if not isinstance(raw, list):
                raise HTTPException(422, "Некорректная геометрия объекта")
            points = [list(convert(*point)) for point in raw if isinstance(point, (list, tuple)) and len(point) == 2]
            if len(points) != len(raw):
                raise HTTPException(422, "Некорректная геометрия объекта")
            points = _source_ring(points, "Препятствие")
            _check_points(state, [tuple(point) for point in points])
            _validated_polygon(points, [], "Препятствие")
            return {"points": points, "holes": [], "shape": "polygon",
                    "coordinate_frame": SOURCE_NATIVE_FRAME}
        if all(key in geometry for key in ("x", "y", "w", "h")):
            try:
                p1 = convert(geometry["x"], geometry["y"])
                p2 = convert(geometry["x"] + geometry["w"], geometry["y"] + geometry["h"])
            except TypeError:
                raise HTTPException(422, "Некорректная геометрия объекта") from None
            x, y = min(p1[0], p2[0]), min(p1[1], p2[1])
            X, Y = max(p1[0], p2[0]), max(p1[1], p2[1])
            if X <= x or Y <= y:
                raise HTTPException(422, "Некорректная геометрия объекта")
            _check_points(state, [(x, y), (X, Y)])
            return {"x": x, "y": y, "w": X - x, "h": Y - y, "shape": "rectangle",
                    "coordinate_frame": SOURCE_NATIVE_FRAME}
        raise HTTPException(422, "Некорректная геометрия объекта")
    raise HTTPException(422, "Некорректная геометрия объекта")


def _migrate_legacy_state(state: ProjectState) -> ProjectState:
    """Convert old viewBox-coordinate projects into explicit source-native geometry."""
    preview = state.source_preview
    if not isinstance(preview, dict) or not isinstance(preview.get("region"), dict):
        return state
    try:
        region = _preview_region(state)
    except HTTPException:
        return state
    for kind in ("room", "wall", "door", "obstacle"):
        collection = getattr(state, f"{kind}s")
        for obj in collection:
            geometry = obj.get("geometry") if isinstance(obj, dict) else None
            if isinstance(geometry, dict) and geometry.get("coordinate_frame") != SOURCE_NATIVE_FRAME:
                try:
                    obj["geometry"] = _normalize_geometry(state, kind, geometry)
                except HTTPException:
                    pass
    scale = state.scale
    if isinstance(scale, dict) and scale.get("coordinate_frame") != SOURCE_NATIVE_FRAME:
        try:
            x1, y1 = _legacy_view_to_source(region, scale["x1"], scale["y1"])
            x2, y2 = _legacy_view_to_source(region, scale["x2"], scale["y2"])
            scale["x1"], scale["y1"], scale["x2"], scale["y2"] = x1, y1, x2, y2
            scale["coordinate_frame"] = SOURCE_NATIVE_FRAME
        except (KeyError, TypeError, ValueError):
            pass
    return state


def _object_polygon(geometry: dict, label: str) -> Polygon:
    if geometry.get("points", geometry.get("shell")) is not None:
        return _polygon_from_editor({"geometry": geometry, "label": label}, label)
    if all(key in geometry for key in ("x", "y", "w", "h")):
        x, y, w, h = (geometry[key] for key in ("x", "y", "w", "h"))
        if (any(isinstance(v, bool) or not isinstance(v, (int, float)) or not isfinite(v) for v in (x, y, w, h))
                or w <= 0 or h <= 0):
            raise HTTPException(422, f"Помещение «{label}»: некорректный прямоугольник")
        return _validated_polygon([[x, y], [x + w, y], [x + w, y + h], [x, y + h]], [], f"Помещение «{label}»")
    raise HTTPException(422, f"Помещение «{label}»: некорректный многоугольник")


def _obstacle_polygon(geometry: dict) -> Polygon:
    if geometry.get("points", geometry.get("shell")) is not None:
        points = _source_ring(geometry.get("points", geometry.get("shell")), "Препятствие")
        return _validated_polygon(points, [], "Препятствие")
    x, y, w, h = (geometry.get(key) for key in ("x", "y", "w", "h"))
    if (any(isinstance(v, bool) or not isinstance(v, (int, float)) or not isfinite(v) for v in (x, y, w, h))
            or w <= 0 or h <= 0):
        raise HTTPException(422, "Препятствие: некорректный прямоугольник")
    return _validated_polygon([[x, y], [x + w, y], [x + w, y + h], [x, y + h]], [], "Препятствие")


def _evaluate_door(state: ProjectState, obj: dict) -> dict:
    geometry = obj.get("geometry") or {}
    attributes = obj.get("attributes") or {}
    opening_kind = str(attributes.get("opening_kind") or "internal")
    base = {"valid": False, "width": attributes.get("width"), "room_ids": [],
            "opening_kind": opening_kind, "error": None}
    if opening_kind not in OPENING_KINDS:
        base["error"] = "Неизвестный тип проёма: выберите внутренний проём или наружный выход"
        return base
    try:
        start = (float(geometry["x1"]), float(geometry["y1"]))
        end = (float(geometry["x2"]), float(geometry["y2"]))
        scale = state.scale or {}
        if scale.get("coordinate_frame") != SOURCE_NATIVE_FRAME:
            raise ValueError
        distance = float(scale["distance"])
        sx1, sy1, sx2, sy2 = (float(scale[key]) for key in ("x1", "y1", "x2", "y2"))
        scale_length = hypot(sx2 - sx1, sy2 - sy1)
        if not all(isfinite(v) for v in (*start, *end, distance, sx1, sy1, sx2, sy2)) or scale_length <= 0 or distance <= 0:
            raise ValueError
        factor = distance / scale_length
        width = hypot(end[0] - start[0], end[1] - start[1]) * factor
    except (KeyError, TypeError, ValueError, ArithmeticError):
        base["error"] = "Дверь: подтвердите масштаб и выберите концы проёма"
        return base
    if not isfinite(width) or width <= 0 or start == end:
        base["error"] = "Дверь: ширина и концы должны быть положительными и конечными"
        return base
    base["width"] = width
    try:
        rooms = []
        room_polys = {}
        for room in state.rooms:
            polygon = _object_polygon(room.get("geometry") or {}, room.get("label") or room["id"])
            rooms.append(room)
            room_polys[room["id"]] = polygon
        geometry = analyse_opening(room_polys, start, end, opening_kind=opening_kind,
                                   tolerance=TOPOLOGY_BOUNDARY_TOLERANCE)
        if geometry is None or len(geometry.room_ids) != (2 if opening_kind == "internal" else 1):
            if opening_kind == "external_exit":
                base["error"] = ("Наружный выход должен иметь ровно один конец на границе одного помещения, "
                                 "второй — вне помещений; включите привязку к рёбрам/вершинам")
            else:
                base["error"] = ("Дверь должна соединять два помещения общей границей или разделёнными контурами: "
                                 "по одному концу на границе каждого из двух помещений; включите привязку к вершинам/рёбрам")
            return base
        room_ids = [rid for rid in (room["id"] for room in rooms) if rid in set(geometry.room_ids)]
        wall_lines = []
        for wall in state.walls:
            q = wall.get("geometry") or {}
            wall_lines.append(LineString(((float(q["x1"]), float(q["y1"])),
                                          (float(q["x2"]), float(q["y2"])))))
        obstacle_polys = [_obstacle_polygon(obstacle.get("geometry") or {})
                          for obstacle in state.obstacles]
        if opening_blocked_by_wall_or_obstacle(start, end, walls=tuple(wall_lines),
                                               obstacles=tuple(obstacle_polys)):
            # Preserve specific user-facing causes for walls and obstacles.
            for wall_line in wall_lines:
                overlap = wall_line.intersection(LineString((start, end))).difference(LineString((start, end)).boundary)
                if not overlap.is_empty:
                    base["room_ids"] = room_ids
                    base["error"] = (f"Дверь «{obj.get('label') or obj.get('id')}» перекрыта физической стеной: "
                                     "удалите или сдвиньте стену, либо перенесите проём")
                    return base
            base["room_ids"] = room_ids
            base["error"] = (f"Дверь «{obj.get('label') or obj.get('id')}» пересекает препятствие: "
                             "перенесите проём или измените препятствие")
            return base
    except (KeyError, TypeError, ValueError, ArithmeticError, HTTPException, GEOSException):
        base["error"] = "Дверь должна соединять два помещения общей границей; проверьте концы проёма и привязку"
        return base
    return {"valid": True, "width": width, "room_ids": room_ids,
            "opening_kind": opening_kind, "error": None}


def _validate_editor_door(state: ProjectState, obj: dict) -> None:
    result = _evaluate_door(state, obj)
    if not result["valid"]:
        raise HTTPException(422, result["error"])
    attributes = obj.get("attributes") or {}
    obj["attributes"] = {"width": result["width"],
                         "passability_attested": attributes.get("passability_attested") is True,
                         "room_ids": list(result["room_ids"]),
                         "opening_kind": result["opening_kind"]}


def _readiness_snapshot(state: ProjectState, request: ReadinessInput, source_path: Path) -> dict:
    if state.source_error:
        raise HTTPException(422, f"Последняя замена исходника отклонена: {state.source_error}")
    if (request.source_sha256 != state.source_sha256
            or request.source_revision != state.source_revision
            or request.draft_fingerprint != _draft_fingerprint(state)):
        raise HTTPException(422, "Проверка готовности относится к устаревшему снимку")
    if not request.reviewer.strip() or not request.scope.strip():
        raise HTTPException(422, "Укажите проверяющего и область проверки")
    expected_ids = {f"{kind}:{obj['id']}" for kind in ("room", "wall", "door", "obstacle")
                    for obj in getattr(state, f"{kind}s")}
    if set(request.decisions) != expected_ids or any(value != "confirm" for value in request.decisions.values()):
        raise HTTPException(422, "Подтвердите каждый объект отдельно")
    precheck_issues = []
    if not state.source_preview or state.source_preview.get("truncated"):
        precheck_issues.append({"code": "SOURCE_NOT_READY",
                                "message": "Полный предпросмотр исходного плана недоступен",
                                "objects": [], "stage": "geometry",
                                "fix": "Загрузите поддерживаемый план без усечения предпросмотра"})
    scale = state.scale or {}
    if not scale.get("attested") or scale.get("coordinate_frame") != SOURCE_NATIVE_FRAME:
        precheck_issues.append({"code": "SCALE_NOT_CONFIRMED",
                                "message": "Масштаб не подтверждён оператором по известному размеру на плане",
                                "objects": [], "stage": "geometry",
                                "fix": "Выберите две точки известного размера на плане и подтвердите масштаб"})
    if not state.rooms:
        precheck_issues.append({"code": "ROOMS_MISSING",
                                "message": "Нет подтверждённых контуров помещений",
                                "objects": [], "stage": "geometry",
                                "fix": "Добавьте и подтвердите помещения по исходному плану"})
    if precheck_issues:
        return {"status": "blocked", "confirmed": False,
                "fingerprint": request.draft_fingerprint, "issues": precheck_issues,
                "portals": [], "room_links": []}
    try:
        for door in state.doors:
            _validate_editor_door(state, dict(door))
        unattested = [dict(door) for door in state.doors
                      if (door.get("attributes") or {}).get("passability_attested") is not True]
        if unattested:
            issues, portals = [], []
            for door in unattested:
                evaluated = _evaluate_door(state, door)
                label = door.get("label") or door.get("id")
                issues.append({
                    "code": "PORTAL_NOT_TRAVERSABLE",
                    "message": f"Проходимость проёма не подтверждена: {label}",
                    "objects": [label], "stage": "routing",
                    "fix": "Выберите дверь, подтвердите проходимость и сохраните её",
                })
                room_ids = evaluated.get("room_ids") or []
                room_from, room_to = (room_ids[0], room_ids[1]) if len(room_ids) == 2 else (None, None)
                geometry = door.get("geometry") or {}
                portals.append({
                    "door_id": door["id"], "room_from": room_from, "room_to": room_to,
                    "midpoint": ((float(geometry["x1"]) + float(geometry["x2"])) / 2,
                                 (float(geometry["y1"]) + float(geometry["y2"])) / 2),
                    "traversable": False,
                    "opening_kind": evaluated.get("opening_kind", "internal"),
                    "gap_start": (float(geometry["x1"]), float(geometry["y1"])),
                    "gap_end": (float(geometry["x2"]), float(geometry["y2"])),
                })
            return {"status": "blocked", "confirmed": False,
                    "fingerprint": request.draft_fingerprint, "issues": issues,
                    "portals": portals, "room_links": []}
        # Use the same trace importer, BuildingModel validator and routing graph
        # as calculation; this endpoint never persists an approval or runs it.
        trace = confirm(state, TraceInput(reviewer=request.reviewer, scope=request.scope,
                                          decisions=request.decisions, confirmed=False),
                        request.draft_fingerprint)
        from tempfile import TemporaryDirectory
        from fire_planner.geometry.manual_trace import apply_manual_trace
        from fire_planner.model.building import RoomAttributes, build_building_model
        from fire_planner.model.validation import validate_model
        from fire_planner.routing.graph import build_graph
        with TemporaryDirectory(prefix="fire-planner-readiness-") as temp:
            root = Path(temp)
            trace_path, approval_path = root / "trace.json", root / "approval.json"
            trace_path.write_text(trace["trace"], encoding="utf-8")
            approval_path.write_text(json.dumps(trace["approval"], ensure_ascii=False), encoding="utf-8")
            reviewed, scale, metadata = apply_manual_trace(
                trace_path, approval_path,
                source_path=source_path, page=state.source_preview.get("page") if state.source_preview["format"] == "pdf" else None,
                layout="Model" if state.source_preview["format"] == "dxf" else None)
            attrs = {key: RoomAttributes(tuple(value["fire_classes"]), value["category"], value["purpose"])
                     for key, value in trace["attributes"].items()}
            model = build_building_model(reviewed, scale=scale,
                                         source_sha256=state.source_sha256,
                                         attributes=attrs)
            report = validate_model(model)
            graph = build_graph(model) if report.routing_ready else None
            messages = {
                "INVALID_POLYGON": "Граница помещения некорректна",
                "ROOM_OVERLAP_UNINTENDED": "Площади помещений перекрываются",
                "INCONSISTENT_UNITS": "Проверьте единицы измерения и масштаб",
                "DOOR_NOT_ADJACENT": "Проём не соединяет два помещения",
                "UNRESOLVED_BOUNDARY": "Граница не замкнута",
                "STALE_REVISION": "Ревизия не подтверждена",
                "MISSING_ATTRIBUTE_NORMATIVE": "Не заполнены атрибуты помещения",
                "PORTAL_NOT_ADJACENT": "Проём расположен вне общей границы",
                "PORTAL_NOT_TRAVERSABLE": "Проходимость проёма не подтверждена",
                "PORTAL_GRAPH_LINK_MISSING": "Нет доступной связи с проёмом из обоих помещений",
                "ROOMS_DISCONNECTED": "Помещения не связаны проходимыми дверями",
                "DOOR_BLOCKED": "Проём перекрыт стеной или препятствием",
                "DOOR_KIND_INVALID": "Некорректный тип проёма",
                "ROOM_NO_ADMISSIBLE_AREA": "В помещении нет допустимой площади для установки",
                "NO_ADMISSIBLE_CANDIDATES": "В помещении нет допустимых позиций установки",
                "REGION_SAMPLING_MISSING": "В помещении не сформированы контрольные точки",
                "NO_WALKABLE_SAMPLES": "Все контрольные точки помещения заняты препятствиями",
            }
            fixes = {
                "INVALID_POLYGON": "Проверьте контур помещения: уберите самопересечения и совпадающие вершины",
                "ROOM_OVERLAP_UNINTENDED": "Сдвиньте общую границу помещений, чтобы площади не перекрывались",
                "INCONSISTENT_UNITS": "Проверьте подтверждённый масштаб по известному размеру и единицы исходника",
                "DOOR_NOT_ADJACENT": "Поставьте оба конца двери на общую границу двух помещений; включите привязку к вершинам/рёбрам",
                "UNRESOLVED_BOUNDARY": "Замкните контур помещения и проверьте привязку крайних вершин",
                "STALE_REVISION": "Повторите проверку готовности для текущего снимка",
                "MISSING_ATTRIBUTE_NORMATIVE": "Заполните категорию, назначение и класс пожара помещения",
                "PORTAL_NOT_ADJACENT": "Поставьте оба конца проёма на общую границу ровно двух помещений; включите привязку",
                "PORTAL_NOT_TRAVERSABLE": "Выберите дверь, подтвердите проходимость и сохраните её",
                "PORTAL_GRAPH_LINK_MISSING": "Уберите препятствия с проверенного пути от центра помещения к проёму или исправьте проём",
                "ROOMS_DISCONNECTED": "Подтвердите проходимость двери между помещениями или добавьте дверь на их общей границе",
                "DOOR_BLOCKED": "Уберите стену или препятствие с проёма либо перенесите проём",
                "DOOR_KIND_INVALID": "Выберите внутренний проём или явный наружный выход",
                "ROOM_NO_ADMISSIBLE_AREA": "Измените контур помещения или уменьшите препятствия; повторите проверку",
                "NO_ADMISSIBLE_CANDIDATES": "Уберите препятствия из допустимой зоны установки или измените контур",
                "REGION_SAMPLING_MISSING": "Проверьте контур помещения и препятствия; повторите проверку",
                "NO_WALKABLE_SAMPLES": "Уберите препятствия или скорректируйте контур помещения; повторите проверку",
            }
            names = {f"{kind}:{obj['id']}": obj["label"] for kind in ("room","wall","door","obstacle")
                     for obj in getattr(state,kind+"s")}
            def issue_text(code, fallback, refs):
                text = messages.get(code, fallback)
                labels = [names.get(ref, ref) for ref in refs if names.get(ref, ref)]
                return f"{text}: {', '.join(labels)}" if labels else text
            issues = [{"code": issue.code, "message": issue_text(issue.code, issue.message, issue.related_object_ids),
                       "objects": [names.get(i,i) for i in issue.related_object_ids],
                       "stage": issue.stage, "fix": fixes.get(issue.code, "Проверьте разметку и атрибуты")} for issue in report.issues]
            if graph is not None:
                issues.extend({"code": diag.code, "message": issue_text(diag.code, diag.message, diag.entity_refs),
                               "objects": [names.get(i,i) for i in diag.entity_refs], "stage": "routing",
                               "fix": fixes.get(diag.code, "Проверьте границы двери и обе комнаты")}
                              for diag in graph.diagnostics)
                linked = {model.rooms[0].room_id}
                for _ in model.rooms:
                    for portal in graph.portals:
                        if portal.traversable and {portal.room_from, portal.room_to} & linked:
                            linked.update((portal.room_from, portal.room_to))
                if any(room.room_id not in linked for room in model.rooms):
                    issues.append({"code": "ROOMS_DISCONNECTED", "message": messages["ROOMS_DISCONNECTED"],
                                   "objects": [], "stage": "routing", "fix": fixes["ROOMS_DISCONNECTED"]})
            sampling_issues = []
            if report.geometry_ready:
                room_labels = {r.room_id: names.get(r.room_id, r.room_id) for r in model.rooms}
                try:
                    candidates = sample_candidates(model, spacing_m=2.0)
                    regions = protected_regions(model, spacing_m=2.0)
                except Exception as exc:
                    code = getattr(exc, "code", "SAMPLING_LIMIT")
                    sampling_issues.append({"code": code,
                                            "message": "Программное формирование контрольных точек и позиций невозможно",
                                            "objects": sorted(room_labels.values()), "stage": "geometry",
                                            "fix": "Сократите размер плана или уменьшите число помещений/препятствий"})
                else:
                    by_room_candidates = {}
                    for candidate in candidates:
                        by_room_candidates.setdefault(candidate.room_id, []).append(candidate)
                    for room in sorted(model.rooms, key=lambda item: item.room_id):
                        label = room_labels[room.room_id]
                        room_candidates = by_room_candidates.get(room.room_id, [])
                        if (not room_candidates
                                or any("ROOM_NO_ADMISSIBLE_AREA" in c.constraints for c in room_candidates)):
                            sampling_issues.append({
                                "code": "ROOM_NO_ADMISSIBLE_AREA",
                                "message": f"Помещение «{label}»: нет допустимой площади для установки устройства с отступом от стен",
                                "objects": [label], "stage": "geometry",
                                "fix": "Измените контур помещения или уменьшите препятствия; повторите проверку",
                            })
                        elif not any(c.admissible for c in room_candidates):
                            sampling_issues.append({
                                "code": "NO_ADMISSIBLE_CANDIDATES",
                                "message": f"Помещение «{label}»: все допустимые позиции заняты препятствиями",
                                "objects": [label], "stage": "geometry",
                                "fix": "Уберите препятствия из допустимой зоны установки или измените контур",
                            })
                    for region in sorted(regions, key=lambda item: item.region_id):
                        label = room_labels.get(region.room_id, region.room_id)
                        if not region.sampled or not region.points:
                            sampling_issues.append({
                                "code": "REGION_SAMPLING_MISSING",
                                "message": f"Помещение «{label}»: контрольные точки не сформированы программно",
                                "objects": [label], "stage": "geometry",
                                "fix": "Проверьте контур помещения и препятствия; повторите проверку",
                            })
                        elif not region.required_samples:
                            sampling_issues.append({
                                "code": "NO_WALKABLE_SAMPLES",
                                "message": f"Помещение «{label}»: все контрольные точки заняты препятствиями",
                                "objects": [label], "stage": "geometry",
                                "fix": "Уберите препятствия или скорректируйте контур помещения; повторите проверку",
                            })
            issues.extend(sampling_issues)
            ready = not issues and report.routing_ready
    except HTTPException:
        raise
    except Exception as exc:
        return {"status": "blocked", "confirmed": False, "fingerprint": request.draft_fingerprint,
                "issues": [{"code": getattr(exc, "code", "READINESS_INVALID"),
                            "message": str(exc), "objects": [], "stage": "geometry",
                            "fix": "Исправьте разметку и повторите проверку"}]}
    return {"status": "ready" if ready else "blocked", "confirmed": False,
            "fingerprint": request.draft_fingerprint, "issues": issues,
            "portals": [vars(p) for p in graph.portals] if graph else [],
            "room_links": [vars(e) for e in graph.edges] if graph else []}


class ProjectStore:
    def __init__(self, root: Path | None = None) -> None:
        self._lock = threading.RLock()
        self.root = root or Path.home() / ".fire-planner"
        self.root.mkdir(parents=True, exist_ok=True)
        self.projects = self.root / "projects"
        self.sources = self.root / "sources"
        self.projects.mkdir(exist_ok=True)
        self.sources.mkdir(exist_ok=True)
        self.state = self._load_latest()
        self.history: list[ProjectState] = []
        self.nonce = secrets.token_urlsafe(24)

    def mutate(self, fn) -> ProjectState:
        with self._lock:
            old = self.state.model_copy(deep=True)
            result = fn(old)
            self.history.append(self.state.model_copy(deep=True))
            result.result = None
            result.trace_confirmation = None
            result.readiness = None
            result.draft_version += 1
            result.replacement_generation = self.state.replacement_generation + 1
            self.state = result
            self.save()
            return result.model_copy(deep=True)

    def save(self) -> None:
        target = self.projects / "current.json"
        temporary = target.with_suffix(".tmp")
        temporary.write_text(self.state.model_dump_json(indent=2), encoding="utf-8")
        temporary.replace(target)

    def _load_latest(self) -> ProjectState:
        target = self.projects / "current.json"
        if not target.exists():
            return ProjectState(name="Новый проект")
        try:
            return _migrate_legacy_state(
                ProjectState.model_validate_json(target.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            return ProjectState(name="Новый проект")


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _draft_fingerprint(state: ProjectState) -> str:
    data = state.model_dump(exclude={"result", "trace_confirmation", "draft_version", "readiness"})
    return _digest(json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")))


def _report_point(point: list[float], report: dict) -> tuple[float, float] | None:
    scale = report.get("scale", {}).get("metres_per_unit")
    bbox = report.get("source", {}).get("bbox")
    if not isinstance(scale, (int, float)) or scale <= 0 or not isinstance(bbox, list) or len(bbox) != 4:
        return None
    left, top, right, bottom = (float(value) for value in bbox)
    return (float(point[0]) / float(scale) - left, bottom - float(point[1]) / float(scale))


def _report_routes(report: dict) -> list[dict]:
    """Return verifier witness routes from evidence, falling back for legacy fixtures."""
    evidence = report.get("evidence")
    if isinstance(evidence, dict) and isinstance(evidence.get("regions"), list):
        routes = []
        for region in evidence["regions"]:
            if not isinstance(region, dict):
                continue
            for sample in region.get("samples") or []:
                if not isinstance(sample, dict):
                    continue
                witness = sample.get("witness")
                if not isinstance(witness, dict):
                    continue
                segments = witness.get("checked_segments")
                if not isinstance(segments, list):
                    continue
                routes.append({
                    "selected": witness.get("candidate_id"),
                    "region": region.get("region_id"),
                    "room_id": sample.get("room_id", region.get("room_id")),
                    "selected_room_id": witness.get("selected_room_id"),
                    "sample_id": sample.get("sample_id"),
                    "length_m": witness.get("length_m"),
                    "checked_segments": segments,
                })
        return routes
    legacy = report.get("routes")
    return legacy if isinstance(legacy, list) else []


def _source_svg(state: ProjectState, report: dict) -> str:
    """Serialize the exact bounded preview and checked evidence in one frame."""
    preview = state.source_preview or {}
    width, height = float(preview.get("width", 1)), float(preview.get("height", 1))
    fingerprint = html.escape(str(state.result.get("fingerprint", "")), quote=True)
    source_hash = html.escape(str(report.get("source", {}).get("sha256", "")), quote=True)
    result_payload = state.result if isinstance(state.result, dict) else {}
    report_id = html.escape(str(report.get("report_id") or result_payload.get("report_id") or ""), quote=True)
    evidence_id = html.escape(str((report.get("evidence") or {}).get("evidence_id") or result_payload.get("evidence_id") or ""), quote=True)
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width:g} {height:g}" '
             f'data-fingerprint="{fingerprint}" data-source-sha256="{source_hash}" '
             f'data-report-id="{report_id}" data-evidence-id="{evidence_id}" '
             'role="img" aria-label="Исходный план с проверенными результатами">',
             '<title>Исходный план и проверенные результаты</title>']
    if preview.get("raster_data_uri"):
        parts.append(f'<image href="{html.escape(preview["raster_data_uri"], quote=True)}" x="0" y="0" '
                     f'width="{width:g}" height="{height:g}"/>')
    for item in ([] if preview.get("format") == "pdf" else preview.get("primitives", [])):
        kind = item.get("kind")
        if kind == "line":
            parts.append('<line class="source" x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}"/>'.format(**item))
        elif kind == "rect":
            parts.append('<rect class="source" x="{x}" y="{y}" width="{w}" height="{h}"/>'.format(**item))
        elif kind == "circle":
            parts.append('<circle class="source" cx="{cx}" cy="{cy}" r="{r}"/>'.format(**item))
        elif kind == "polyline":
            points = " ".join(f"{p[0]},{p[1]}" for p in item.get("points", []))
            tag = "polygon" if item.get("closed") else "polyline"
            parts.append(f'<{tag} class="source" fill="none" stroke="#3d6fa3" points="{html.escape(points, quote=True)}"/>')
        elif kind == "text":
            parts.append(f'<text x="{item["x"]}" y="{item["y"]}">{html.escape(item["text"])}</text>')
    selected = report.get("placement", {}).get("selected", [])
    for index, item in enumerate(selected, 1):
        point = _report_point([item["x"], item["y"]], report)
        if point:
            parts.append(f'<circle class="selected" data-id="{html.escape(str(item.get("candidate_id", "")), quote=True)}" '
                         f'cx="{point[0]:.6g}" cy="{point[1]:.6g}" r="{max(width, height) * .012:.6g}"/>')
            parts.append(f'<text class="device-label" font-size="{max(width, height) * .018:.6g}" '
                         f'x="{point[0] + max(width, height) * .018:.6g}" '
                         f'y="{point[1] - max(width, height) * .015:.6g}">ОТ-{index}</text>')
    for route in _report_routes(report):
        for segment in route.get("checked_segments", []):
            a, b = _report_point(segment[0], report), _report_point(segment[1], report)
            if a and b:
                parts.append(f'<line class="checked-route" data-sample-id="{html.escape(str(route.get("sample_id", "")), quote=True)}" '
                             f'x1="{a[0]:.6g}" y1="{a[1]:.6g}" '
                             f'x2="{b[0]:.6g}" y2="{b[1]:.6g}"/>')
    parts.append('</svg>')
    return "".join(parts)


def _html_report(state: ProjectState, result: dict, report: dict, *,
                 expected_fingerprint: str | None = None) -> str:
    model = build_report_model(
        state, result, report, expected_fingerprint=expected_fingerprint)
    return render_engineering_html(model, _source_svg(state, report))


def _report_export(model, fmt: str) -> Response:
    if fmt == "docx":
        data = render_docx(model)
        return Response(
            data,
            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            headers={"Content-Disposition": 'attachment; filename="engineering-report.docx"'},
        )
    if fmt == "pdf":
        data = render_pdf(model)
        return Response(
            data, media_type="application/pdf",
            headers={"Content-Disposition": 'attachment; filename="engineering-report.pdf"'},
        )
    raise HTTPException(404, "Формат не поддерживается")


def create_app(data_root: Path | None = None, *, host: str = "127.0.0.1", port: int = 8765) -> FastAPI:
    root = data_root or (Path(__import__("os").environ["FIRE_PLANNER_DATA_ROOT"]) if __import__("os").environ.get("FIRE_PLANNER_DATA_ROOT") else None)
    store = ProjectStore(root)
    app = FastAPI(title="Планировщик огнетушителей", version=APP_VERSION, docs_url=None, redoc_url=None)
    if host not in {"127.0.0.1", "localhost"} or not 1 <= port <= 65535:
        raise ValueError("Недопустимый локальный адрес")
    authorities = {f"{host}:{port}"}
    if port == 80:
        authorities.add(host)
    origins = {"http://" + authority for authority in authorities}

    @app.middleware("http")
    async def loopback_guard(request: Request, call_next):
        hosts = request.headers.getlist("host")
        if len(hosts) != 1 or hosts[0] not in authorities:
            return JSONResponse({"detail": "Недействительный локальный Host"}, status_code=400)
        supplied = request.headers.getlist("origin")
        if supplied and (len(supplied) != 1 or supplied[0] not in origins):
            return JSONResponse({"detail": "Разрешён только локальный Origin"}, status_code=403)
        if request.method in {"POST", "PUT", "PATCH", "DELETE"} and request.headers.get("x-gui-nonce") != store.nonce:
            return JSONResponse({"detail": "Недействительный локальный nonce"}, status_code=403)
        if request.method == "POST" and request.url.path == "/api/source":
            # Even a body rejected before endpoint validation invalidates the old export.
            with store._lock:
                store.mutate(lambda s: s.model_copy(update={"source_error": "Новая ревизия не подтверждена"}))
                request.state.admission = (store.state, store.state.replacement_generation)
        if request.headers.get("content-length") and int(request.headers["content-length"]) > MAX_JSON:
            return JSONResponse({"detail":"Запрос слишком велик"}, status_code=413)
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self'; img-src 'self' data:"
        response.headers["Cache-Control"] = "no-store"
        return response

    frontend = Path(__file__).with_name("frontend")

    @app.get("/", response_class=HTMLResponse)
    async def index() -> HTMLResponse:
        return HTMLResponse((frontend / "index.html").read_text(encoding="utf-8"))

    @app.get("/assets/{asset}")
    async def asset(asset: str) -> Response:
        allowed = {"styles.css": "text/css", "app.js": "text/javascript"}
        if asset not in allowed:
            raise HTTPException(404, "Ресурс не найден")
        return Response((frontend / asset).read_text(encoding="utf-8"), media_type=allowed[asset])

    @app.get("/api/session")
    async def session() -> dict:
        return {"nonce": store.nonce, "version": APP_VERSION,
                "runtime": "frozen" if getattr(sys, "frozen", False) else "source",
                "draft_fingerprint": _draft_fingerprint(store.state), "state": store.state.model_dump()}

    @app.post("/api/project")
    async def project(payload: dict) -> dict:
        name = str(payload.get("name", "Новый проект"))[:120]
        state = store.mutate(lambda s: ProjectState(name=name))
        return state.model_dump()

    @app.get("/api/projects")
    async def projects() -> dict:
        return {"projects": [p.stem for p in store.projects.glob("*.json")]}

    @app.post("/api/project/save")
    async def save_project() -> dict:
        store.save()
        return {"saved": True, "name": store.state.name}

    @app.post("/api/project/reopen")
    async def reopen_project() -> dict:
        store.state = store._load_latest()
        return store.state.model_dump()

    @app.post("/api/source")
    async def source(payload: SourceInput, request: Request) -> dict:
        admitted, generation = request.state.admission

        def finish(change):
            with store._lock:
                if store.state is not admitted or store.state.replacement_generation != generation:
                    raise HTTPException(409, "Запрос замены исходника устарел")
                return store.mutate(change)

        if payload.rotation:
            raise HTTPException(422, "Поворот исходника не поддерживается")
        if payload.content_b64 is not None:
            try:
                source_bytes = base64.b64decode(payload.content_b64, validate=True)
            except ValueError as exc:
                raise HTTPException(422, "Некорректные двоичные данные") from exc
        elif payload.content is not None:
            source_bytes = payload.content.encode("utf-8")
        else:
            raise HTTPException(422, "Не переданы байты исходника")
        if not source_bytes or len(source_bytes) > MAX_SOURCE_BYTES:
            raise HTTPException(413, "Исходник пуст или превышает ограничение 50 МБ")
        try:
            preview = await asyncio.wait_for(
                asyncio.to_thread(build_preview, source_bytes, payload.filename,
                                   payload.page, payload.region),
                timeout=PREVIEW_TIMEOUT_SECONDS,
            )
        except asyncio.TimeoutError as exc:
            finish(lambda s: s.model_copy(update={"result": None,
                                                   "source_error": "Превышено время preview (45 с)"}))
            raise HTTPException(422, "Preview превысил ограничение времени 45 с") from exc
        except ValueError as exc:
            finish(lambda s: s.model_copy(update={"result": None, "source_error": str(exc)}))
            raise HTTPException(422, str(exc)) from exc
        digest = hashlib.sha256(source_bytes).hexdigest()
        source_path = store.sources / digest
        def change(s: ProjectState) -> ProjectState:
            if not source_path.exists():
                temporary = source_path.with_suffix(".tmp")
                temporary.write_bytes(source_bytes)
                temporary.replace(source_path)
            s.source_sha256, s.source_revision = digest, s.source_revision + 1
            s.rooms, s.walls, s.doors, s.obstacles, s.scale = [], [], [], [], None
            s.source_preview, s.source_error, s.result = preview, None, None
            s.readiness = None
            return s
        state = finish(change)
        return {"source_sha256": digest, "source_revision": state.source_revision, "preview": {"filename": payload.filename, "page": payload.page, "region": payload.region, "rotation": payload.rotation, "bytes": len(source_bytes), "status": "rendered", "geometry": preview}}

    @app.post("/api/scale")
    async def scale(payload: ScaleInput) -> dict:
        if not payload.attested:
            raise HTTPException(422, "Требуется явное подтверждение масштаба человеком")
        def change(s: ProjectState) -> ProjectState:
            region = _preview_region(s)
            if payload.coordinate_frame == SOURCE_NATIVE_FRAME:
                x1, y1, x2, y2 = payload.x1, payload.y1, payload.x2, payload.y2
            else:
                x1, y1 = _legacy_view_to_source(region, payload.x1, payload.y1)
                x2, y2 = _legacy_view_to_source(region, payload.x2, payload.y2)
            _check_points(s, [(x1, y1), (x2, y2)])
            if (x1, y1) == (x2, y2):
                raise HTTPException(422, "Точки масштаба должны различаться")
            s.scale = {"x1": float(x1), "y1": float(y1), "x2": float(x2), "y2": float(y2),
                       "distance": float(payload.distance), "attested": True,
                       "coordinate_frame": SOURCE_NATIVE_FRAME}
            for door in s.doors:
                door.setdefault("attributes", {})["passability_attested"] = False
                _validate_editor_door(s, door)
            s.result = None
            return s
        return store.mutate(change).model_dump()

    @app.post("/api/trace")
    async def trace(payload: TraceInput) -> dict:
        current = store.state
        if not payload.confirmed:
            store.mutate(lambda s: s)
            return store.state.model_dump()
        expected = _draft_fingerprint(current)
        if not current.readiness or current.readiness.get("status") != "ready" or current.readiness.get("fingerprint") != expected:
            raise HTTPException(422, "Сначала проверьте готовность текущего снимка")
        if payload.source_sha256 != current.source_sha256 or payload.source_revision != current.source_revision or payload.draft_fingerprint != expected:
            raise HTTPException(422, "Подтверждение трассы не совпадает с текущим снимком проекта")
        def change(s: ProjectState) -> ProjectState:
            try:
                s.trace_confirmation = confirm(s, payload, expected)
            except (ValueError, KeyError, TypeError, ArithmeticError, AttributeError) as exc:
                raise HTTPException(422, f"Подтверждение невозможно: {exc}") from exc
            s.result = None
            return s
        # confirmation itself is an explicit action, but must not be invalidated by mutate's generic draft rule
        result = change(current.model_copy(deep=True)); result.draft_version += 1; store.history.append(current.model_copy(deep=True)); store.state = result; store.save()
        return result.model_dump()

    @app.post("/api/object")
    async def object_(payload: ObjectInput) -> dict:
        current = store.state
        if payload.draft_version and payload.draft_version != current.draft_version:
            raise HTTPException(409, "Черновик устарел; перечитайте проект")
        collections = {"room": "rooms", "wall": "walls", "door": "doors", "obstacle": "obstacles"}
        def change(s: ProjectState) -> ProjectState:
            collection = getattr(s, collections[payload.kind])
            match = next((item for item in collection if item.get("id") == payload.object_id), None)
            if payload.action in ("update", "delete") and match is None:
                raise HTTPException(404, "Объект не найден")
            before_doors = {door["id"]: _evaluate_door(s, door) for door in s.doors}
            old_geometry = match.get("geometry") if match is not None else None
            candidate = None
            geometry = None
            if payload.action != "delete":
                geometry = _normalize_geometry(s, payload.kind, payload.geometry)
                candidate = {"id": payload.object_id or uuid.uuid4().hex,
                             "geometry": geometry, "label": payload.label,
                             "attributes": payload.attributes}
                if payload.kind == "door":
                    requested = dict(payload.attributes or {})
                    old_kind = (match.get("attributes") or {}).get("opening_kind", "internal") if match is not None else None
                    if "opening_kind" not in requested and old_kind is not None:
                        requested["opening_kind"] = old_kind
                    kind_changed = old_kind is not None and requested.get("opening_kind", "internal") != old_kind
                    if payload.action == "add" or old_geometry != geometry or kind_changed:
                        requested["passability_attested"] = False
                    candidate["attributes"] = requested
                    _validate_editor_door(s, candidate)
            if payload.action == "add":
                if payload.object_id or sum(len(getattr(s, k)) for k in collections.values()) >= 256:
                    raise HTTPException(422, "Добавление объекта невозможно: неверный ID или превышен лимит")
                collection.append(candidate)
            elif payload.action == "delete":
                collection.remove(match)
            else:
                match.update(candidate)
            if payload.kind == "door":
                if payload.action != "delete" and payload.action == "update" and old_geometry == geometry:
                    # Attestation-only updates preserve explicit operator state; geometry edits were reset above.
                    pass
            else:
                geometry_changed = payload.action != "update" or old_geometry != geometry
                if geometry_changed:
                    for door in s.doors:
                        before = before_doors.get(door["id"], {"valid": False, "width": None, "room_ids": [], "error": "new"})
                        after = _evaluate_door(s, door)
                        affected = before != after
                        if payload.kind == "room" and payload.action != "delete":
                            if payload.object_id in (before.get("room_ids") or ()) or payload.object_id in (after.get("room_ids") or ()):
                                affected = True
                        attrs = door.setdefault("attributes", {})
                        if after["width"] is not None:
                            attrs["width"] = after["width"]
                        attrs["room_ids"] = list(after["room_ids"])
                        if affected or not after["valid"]:
                            attrs["passability_attested"] = False
            return s
        return store.mutate(change).model_dump()

    @app.post("/api/readiness")
    async def readiness(payload: ReadinessInput) -> dict:
        result = _readiness_snapshot(store.state, payload, store.sources / (store.state.source_sha256 or ""))
        with store._lock:
            if result["fingerprint"] == _draft_fingerprint(store.state):
                store.state.readiness = result
                store.save()
        return result

    @app.post("/api/undo")
    async def undo() -> dict:
        if not store.history:
            raise HTTPException(409, "Нет изменения для отмены")
        store.state = store.history.pop()
        store.state.result = None; store.state.trace_confirmation = None; store.state.readiness = None; store.state.draft_version += 1
        store.save()
        return store.state.model_dump()

    @app.post("/api/settings")
    async def settings(payload: dict) -> dict:
        profile = payload.get("profile")
        if profile != "experimental":
            raise HTTPException(422, "Доступен только явный experimental профиль")
        def change(s: ProjectState) -> ProjectState:
            s.profile = profile; s.settings_revision += 1
            return s
        return store.mutate(change).model_dump()

    @app.post("/api/run")
    async def run() -> dict:
        s = store.state
        generation = s.replacement_generation
        reasons = []
        if not s.source_sha256: reasons.append("Не загружен исходный файл")
        if s.source_error: reasons.append(f"Последняя замена исходника отклонена: {s.source_error}")
        if not s.scale or not s.scale.get("attested"): reasons.append("Масштаб не подтверждён человеком")
        if not s.trace_confirmation: reasons.append("Трасса помещения не подтверждена текущим снимком")
        if not s.readiness or s.readiness.get("status") != "ready" or s.readiness.get("fingerprint") != _draft_fingerprint(s):
            reasons.append("Проверка готовности не подтверждена для текущего снимка")
        if s.trace_confirmation and s.trace_confirmation.get("draft_fingerprint") != _draft_fingerprint(s): reasons.append("Подтверждение устарело после изменения черновика")
        if not s.rooms: reasons.append("Нет подтверждённых помещений")
        if reasons:
            return {"status": "not_ready", "reasons": reasons, "result": None}
        fingerprint = _draft_fingerprint(s)
        s.result = None
        store.save()
        if s.trace_confirmation.get('approval', {}).get('source_sha256') != s.source_sha256:
            return {"status":"blocked","reasons":["Требуется новое подтверждение"],"result":None}
        try:
            result = await asyncio.to_thread(execute_adapter, s.trace_confirmation, store.sources / s.source_sha256)
        except (RuntimeError, OSError) as exc:
            return {"status": "blocked", "reasons": [str(exc)], "result": None}
        if store.state is not s or store.state.replacement_generation != generation or result.get("fingerprint") != fingerprint:
            return {"status": "blocked", "reasons": ["adapter вернул результат для другого снимка"], "result": None}
        result["fingerprint"] = fingerprint
        result["profile"] = s.profile
        current = store.state.model_copy(deep=True)
        current.result = result
        store.state = current
        store.save()
        return result

    @app.get("/api/export/{format}")
    async def export(format: str) -> Response:
        if format not in {"json", "html", "svg", "docx", "pdf"}:
            raise HTTPException(404, "Формат не поддерживается")
        result = store.state.result or {}
        report = result.get("report", {})
        approval = (store.state.trace_confirmation or {}).get("approval", {})
        expected = _draft_fingerprint(store.state)
        if not (result.get("status") == "verified" and manual_available() and result.get("fingerprint") == expected
                and report.get("source", {}).get("sha256") == store.state.source_sha256
                and approval and report.get("source", {}).get("trace_sha256") == approval["trace_sha256"]):
            raise HTTPException(409, "Экспорт расчёта заблокирован: verified adapter не выдал результат")
        if format in {"json", "svg"}:
            data = json.dumps(result, ensure_ascii=False, indent=2)
            headers = {"Content-Disposition": f'attachment; filename="placement.{format}"'}
            if format == "json":
                return Response(data, media_type="application/json", headers=headers)
            return Response(_source_svg(store.state, report), media_type="image/svg+xml", headers=headers)
        try:
            model = build_report_model(store.state, result, report,
                                       expected_fingerprint=expected)
            if format == "html":
                headers = {"Content-Disposition": f'attachment; filename="placement.{format}"'}
                return HTMLResponse(render_engineering_html(model, _source_svg(store.state, report)),
                                    headers=headers)
            return _report_export(model, format)
        except ReportGateError as exc:
            raise HTTPException(409, f"Экспорт отчёта заблокирован: {exc}") from exc
        except ReportLimitError as exc:
            raise HTTPException(413, str(exc)) from exc
        except ReportError as exc:
            raise HTTPException(503, str(exc)) from exc

    return app


app = create_app()


def main() -> None:
    if sys.argv[1:2] == ["--manual-place-worker"]:
        from fire_planner.__main__ import main as cli
        raise SystemExit(cli(["place", *sys.argv[2:]]))
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    if args.host not in {"127.0.0.1", "localhost"}:
        raise SystemExit("GUI разрешён только на loopback")
    import uvicorn
    uvicorn.run(create_app(host=args.host, port=args.port), host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
