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
from math import isfinite

from shapely.geometry import LineString, Polygon
from shapely.errors import GEOSException

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, Field
from .preview import build_preview
from .adapter import confirm, execute as execute_adapter, manual_available

APP_VERSION = "gui-v0.1.1"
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


def _check_points(state, pairs):
    preview = state.source_preview
    if not preview or state.source_error:
        raise HTTPException(422, "Сначала загрузите исходный план")
    w, h = preview["width"], preview["height"]
    k = min(936 / w, 536 / h)
    dx, dy = (1000-w*k)/2, (600-h*k)/2
    eps = max(w,h)*k*1e-9
    for x,y in pairs:
        if not (dx-eps <= x <= 1000-dx+eps and dy-eps <= y <= 600-dy+eps):
            raise HTTPException(422, "Точка за пределами выбранной области")


def _polygon_from_editor(obj: dict, object_id: str) -> Polygon:
    geometry = obj.get("geometry") or {}
    points = geometry.get("points", geometry.get("shell"))
    if not isinstance(points, list) or not 3 <= len(points) <= 1024:
        raise HTTPException(422, f"Помещение «{obj.get('label') or object_id}»: нужен замкнутый многоугольник")
    try:
        values = [(float(point[0]), float(point[1])) for point in points]
        polygon = Polygon(values, geometry.get("holes", []))
    except (TypeError, ValueError, IndexError, GEOSException):
        raise HTTPException(422, f"Помещение «{obj.get('label') or object_id}»: некорректный многоугольник") from None
    if not all(isfinite(value) for point in values for value in point) or not polygon.is_valid or polygon.area <= 0:
        raise HTTPException(422, f"Помещение «{obj.get('label') or object_id}»: самопересечение или нулевая площадь")
    return polygon


def _validate_editor_door(state: ProjectState, obj: dict) -> None:
    geometry, attributes = obj.get("geometry") or {}, obj.get("attributes") or {}
    try:
        start = (float(geometry["x1"]), float(geometry["y1"]))
        end = (float(geometry["x2"]), float(geometry["y2"]))
        scale = state.scale or {}
        factor = scale["distance"] / ((scale["x2"]-scale["x1"])**2 + (scale["y2"]-scale["y1"])**2)**0.5
        width = ((end[0]-start[0])**2 + (end[1]-start[1])**2)**0.5 * factor
    except (KeyError, TypeError, ValueError, ArithmeticError):
        raise HTTPException(422, "Дверь: подтвердите масштаб и выберите концы проёма") from None
    if (not all(isfinite(value) for point in (start, end) for value in point)
            or not isfinite(width) or width <= 0 or start == end):
        raise HTTPException(422, "Дверь: ширина и концы должны быть положительными и конечными")
    rooms = [(room, _polygon_from_editor(room, room["id"])) for room in state.rooms]
    segment = LineString((start, end))
    adjacent = [room for room, polygon in rooms
                if polygon.exterior.buffer(TOPOLOGY_BOUNDARY_TOLERANCE).covers(segment)]
    if len(adjacent) != 2:
        raise HTTPException(422, "Дверь должна соединять ровно два помещения общей границей")
    for wall in state.walls:
        q = wall.get("geometry") or {}
        wall_segment = LineString(((float(q["x1"]), float(q["y1"])),
                                   (float(q["x2"]), float(q["y2"]))))
        if not wall_segment.intersection(segment).difference(segment.boundary).is_empty:
            raise HTTPException(422, f"Дверь «{obj.get('label') or obj['id']}» перекрыта физической стеной")
    for obstacle in state.obstacles:
        q = obstacle["geometry"]
        x,y,X,Y = q["x"], q["y"], q["x"]+q["w"], q["y"]+q["h"]
        obstacle_polygon = Polygon(((x,y),(X,y),(X,Y),(x,Y)))
        if obstacle_polygon.intersects(segment):
            raise HTTPException(422, f"Дверь «{obj.get('label') or obj['id']}» пересекает препятствие")
    obj["attributes"] = {"width": width, "passability_attested": attributes.get("passability_attested") is True,
                         "room_ids": [room["id"] for room in adjacent]}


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
    try:
        for door in state.doors:
            _validate_editor_door(state, dict(door))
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
            }
            names = {f"{kind}:{obj['id']}": obj["label"] for kind in ("room","wall","door","obstacle")
                     for obj in getattr(state,kind+"s")}
            issues = [{"code": issue.code, "message": messages.get(issue.code,issue.message),
                       "objects": [names.get(i,i) for i in issue.related_object_ids],
                       "stage": issue.stage, "fix": "Проверьте разметку и атрибуты"} for issue in report.issues]
            if graph is not None:
                issues.extend({"code": diag.code, "message": messages.get(diag.code,diag.message),
                               "objects": [names.get(i,i) for i in diag.entity_refs], "stage": "routing",
                               "fix": "Проверьте границы двери и обе комнаты"}
                              for diag in graph.diagnostics)
                linked = {model.rooms[0].room_id}
                for _ in model.rooms:
                    for portal in graph.portals:
                        if portal.traversable and {portal.room_from, portal.room_to} & linked:
                            linked.update((portal.room_from, portal.room_to))
                if any(room.room_id not in linked for room in model.rooms):
                    issues.append({"code": "ROOMS_DISCONNECTED", "message": "Помещения не связаны проходимыми дверями",
                                   "objects": [], "stage": "routing", "fix": "Проверьте проёмы"})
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
            return ProjectState.model_validate_json(target.read_text(encoding="utf-8"))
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


def _source_svg(state: ProjectState, report: dict) -> str:
    """Serialize the exact bounded preview and checked evidence in one frame."""
    preview = state.source_preview or {}
    width, height = float(preview.get("width", 1)), float(preview.get("height", 1))
    fingerprint = html.escape(str(state.result.get("fingerprint", "")), quote=True)
    source_hash = html.escape(str(report.get("source", {}).get("sha256", "")), quote=True)
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width:g} {height:g}" '
             f'data-fingerprint="{fingerprint}" data-source-sha256="{source_hash}" '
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
    for item in selected:
        point = _report_point([item["x"], item["y"]], report)
        if point:
            parts.append(f'<circle class="selected" data-id="{html.escape(str(item.get("candidate_id", "")), quote=True)}" '
                         f'cx="{point[0]:.6g}" cy="{point[1]:.6g}" r="{max(width, height) * .012:.6g}"/>')
    for route in report.get("routes", []):
        for segment in route.get("checked_segments", []):
            a, b = _report_point(segment[0], report), _report_point(segment[1], report)
            if a and b:
                parts.append(f'<line class="checked-route" x1="{a[0]:.6g}" y1="{a[1]:.6g}" '
                             f'x2="{b[0]:.6g}" y2="{b[1]:.6g}"/>')
    parts.append('</svg>')
    return "".join(parts)


def _html_report(state: ProjectState, result: dict, report: dict) -> str:
    esc = lambda value: html.escape(str(value), quote=True)
    attr_values = {
        "office": "Офис",
        "archive": "Архив",
        "warehouse": "Склад",
        "production": "Производственное помещение",
        "A": "Класс A",
        "B": "Класс B",
        "C": "Класс C",
        "D": "Класс D",
        "E": "Класс E",
    }
    parameter_labels = {
        "spacing": ("Шаг размещения", "м"),
        "margin": ("Отступ от границы", "м"),
        "max_distance": ("Максимальная проверяемая дистанция", "м"),
        "min_per_floor": ("Минимум на этаж", "шт."),
        "max_primitives": ("Максимум примитивов", "шт."),
    }

    def friendly_attr(value):
        return attr_values.get(str(value), value)

    def formatted_parameter(key, value):
        label, unit = parameter_labels.get(key, (key, ""))
        if value is None:
            rendered = "не задано"
        elif isinstance(value, float):
            rendered = f"{value:.3f}"
        else:
            rendered = str(value)
        return f"<dt>{esc(label)}</dt><dd>{esc(rendered)}{(' ' + esc(unit)) if unit else ''}</dd>"

    source = report.get("source", {})
    placement = report.get("placement", {})
    profile = report.get("profile", {})
    rows = "".join(
        f"<tr><td>{esc(room.get('label') or room.get('id'))}</td><td>{esc(friendly_attr(room.get('attributes', {}).get('category', '')))}</td>"
        f"<td>{esc(friendly_attr(room.get('attributes', {}).get('purpose', '')))}</td><td>{esc(friendly_attr(room.get('attributes', {}).get('fire_class', '')))}</td></tr>"
        for room in state.rooms)
    rooms_by_id = {str(room.get("id")): room for room in state.rooms}
    selected = "".join(
        f"<li><strong>ОТ-{index}</strong> — {esc(room.get('label') or room.get('id') or 'Помещение не подтверждено')}; "
        f"{esc({'extinguisher': 'огнетушитель'}.get(profile.get('device_type'), profile.get('device_type', 'оборудование')))}; "
        f"координаты плана: {float(item['x']):.3f}, {float(item['y']):.3f}</li>"
        for index, item in enumerate(placement.get("selected", []), 1)
        for room in [rooms_by_id.get(str(item.get("room_id")), {})]
    )
    route_distance = sum(float(segment[2]) for route in report.get("routes", [])
                         for segment in route.get("checked_segments", []))
    topology = state.readiness or {}
    limitations = "".join(f"<li>{esc(item)}</li>" for item in report.get("limitations", []))
    svg = _source_svg(state, report)
    return f"""<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="result-fingerprint" content="{esc(result.get('fingerprint', ''))}"><title>Исследовательский отчёт — {esc(state.name)}</title>
<style>body{{font:16px system-ui;max-width:1100px;margin:2rem auto;color:#17201d}}table{{border-collapse:collapse}}td,th{{border:1px solid #bbc8c1;padding:.45rem}}svg{{max-width:100%;height:auto;border:1px solid #bbc8c1}}.selected{{fill:#e2a84a;stroke:#173d35;stroke-width:.2}}.checked-route{{stroke:#b14a3b;stroke-width:.3;stroke-dasharray:1 1}}.source{{stroke:#3d6fa3;fill:none;stroke-width:.2}}</style>
<style>body{{padding:0 1rem;overflow-wrap:anywhere}}figure{{margin:1rem 0}}figure svg{{display:block;width:100%;max-height:48vh;background:#fafafa}}figure .source,figure .checked-route,figure .selected{{vector-effect:non-scaling-stroke;stroke-width:2px}}figure .checked-route{{stroke-dasharray:6 4}}@media(min-width:900px){{figure{{float:right;width:44%;margin:0 0 1rem 2rem}}}}</style>
<h1>Исследовательский отчёт по размещению</h1><p><b>Проект:</b> {esc(state.name)}</p>
<p><b>Исходник:</b> {esc(source.get('format', ''))}, ревизия {esc(state.source_revision)}, SHA-256: {esc(state.source_sha256 or '')}</p>
<p><b>Статус проверки:</b> экспериментальный; нормативное соответствие не подтверждено.</p>
<figure><h2>Исходный план и легенда</h2>{svg}<figcaption>Жёлтый круг — позиция; красный пунктир — только проверенные сегменты маршрута.</figcaption></figure>
<h2>Помещения и атрибуты</h2><table><tr><th>Помещение</th><th>Категория</th><th>Назначение</th><th>Класс пожара</th></tr>{rows}</table>
 <h2>Результат</h2><p>Позиции: {len(placement.get('selected', []))}; непокрытые области: {len(placement.get('uncovered', []))}; суммарная длина проверенных сегментов маршрута: {route_distance:.3f} м; масштаб: {esc(report.get('scale', {}).get('metres_per_unit'))} м/ед.</p>
 <p>Профиль: {esc(profile.get('profile_id', ''))}; режим: экспериментальный; оборудование: {esc({'extinguisher': 'огнетушитель'}.get(profile.get('device_type'), profile.get('device_type', 'не указано')))}</p>
 <h3>Параметры расчёта</h3><dl>{''.join(formatted_parameter(key, value) for key, value in report.get('parameters', {}).items())}</dl>
<ul>{selected}</ul>
<h2>Топология</h2><p>Связи помещений: {len(topology.get('room_links', []))}; проёмы: {len(topology.get('portals', []))}.</p>
<h2>Ограничения</h2><ul>{limitations}</ul><p>Граф топологии и расстояния взяты из проверочного отчёта. Прямые линии вместо проверенных сегментов не рисуются. Контур всей площади не доказывается.</p>
</html>"""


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
        return {"nonce": store.nonce, "version": APP_VERSION, "draft_fingerprint": _draft_fingerprint(store.state), "state": store.state.model_dump()}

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
            _check_points(s, [(payload.x1,payload.y1),(payload.x2,payload.y2)])
            if (payload.x1,payload.y1) == (payload.x2,payload.y2):
                raise HTTPException(422, "Точки масштаба должны различаться")
            s.scale = payload.model_dump()
            for door in s.doors:
                door["attributes"]["passability_attested"] = False
                _validate_editor_door(s,door)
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
            candidate = {"id": payload.object_id or uuid.uuid4().hex,
                         "geometry": payload.geometry, "label": payload.label,
                         "attributes": payload.attributes}
            if payload.action != "delete":
                q = payload.geometry
                try:
                    if payload.kind == "room":
                        polygon = _polygon_from_editor(candidate, candidate["id"])
                        pairs = [p for ring in [polygon.exterior, *polygon.interiors] for p in ring.coords]
                    elif payload.kind == "obstacle":
                        if q["w"] <= 0 or q["h"] <= 0:
                            raise ValueError()
                        pairs = [(q["x"], q["y"]), (q["x"]+q["w"], q["y"]+q["h"])]
                    else:
                        pairs = [(q["x1"], q["y1"]), (q["x2"], q["y2"])]
                        if pairs[0] == pairs[1]:
                            raise ValueError()
                    _check_points(s, pairs)
                except (KeyError, ValueError, TypeError, ArithmeticError):
                    raise HTTPException(422, "Некорректная геометрия объекта") from None
                if payload.kind == "door":
                    _validate_editor_door(s, candidate)
            if payload.action == "add":
                if payload.object_id or sum(len(getattr(s,k)) for k in collections.values()) >= 256:
                    raise HTTPException(422, "Добавление объекта невозможно: неверный ID или превышен лимит")
                collection.append(candidate)
            else:
                match = next((item for item in collection if item.get("id") == payload.object_id), None)
                if match is None: raise HTTPException(404, "Объект не найден")
                if payload.action == "delete": collection.remove(match)
                else: match.update(candidate)
            if payload.kind != "door":
                for door in s.doors:
                    _validate_editor_door(s, door)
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
        if format not in {"json", "html", "svg"}:
            raise HTTPException(404, "Формат не поддерживается")
        result = store.state.result or {}
        report = result.get("report", {})
        approval = (store.state.trace_confirmation or {}).get("approval", {})
        if not (result.get("status") == "verified" and manual_available() and result.get("fingerprint") == _draft_fingerprint(store.state)
                and report.get("source", {}).get("sha256") == store.state.source_sha256
                and approval and report.get("source", {}).get("trace_sha256") == approval["trace_sha256"]):
            raise HTTPException(409, "Экспорт расчёта заблокирован: verified adapter не выдал результат")
        data = json.dumps(result, ensure_ascii=False, indent=2)
        headers = {"Content-Disposition": f'attachment; filename="placement.{format}"'}
        if format == "json": return Response(data, media_type="application/json", headers=headers)
        if format == "html":
            return HTMLResponse(_html_report(store.state, result, report), headers=headers)
        return Response(_source_svg(store.state, report), media_type="image/svg+xml", headers=headers)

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
