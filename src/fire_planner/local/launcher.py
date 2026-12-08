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

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, Field
from .preview import build_preview
from .adapter import confirm, execute as execute_adapter, manual_available

APP_VERSION = "gui-slice-1"
MAX_JSON = 1_000_000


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


class SourceInput(BaseModel):
    filename: str = Field(min_length=1, max_length=120)
    content: str | None = Field(default=None, max_length=800_000)
    content_b64: str | None = Field(default=None, max_length=1_200_000)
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
    data = state.model_dump(exclude={"result", "trace_confirmation", "draft_version"})
    return _digest(json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")))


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
        response.headers["Content-Security-Policy"] = "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self'"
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
        if not source_bytes or len(source_bytes) > 800_000:
            raise HTTPException(413, "Исходник пуст или превышает ограничение 800 КБ")
        try:
            preview = await asyncio.to_thread(build_preview, source_bytes, payload.filename, payload.page, payload.region)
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
            return s
        state = finish(change)
        return {"source_sha256": digest, "source_revision": state.source_revision, "preview": {"filename": payload.filename, "page": payload.page, "region": payload.region, "rotation": payload.rotation, "bytes": len(source_bytes), "status": "rendered", "geometry": preview}}

    @app.post("/api/scale")
    async def scale(payload: ScaleInput) -> dict:
        if not payload.attested:
            raise HTTPException(422, "Требуется явное подтверждение масштаба человеком")
        def change(s: ProjectState) -> ProjectState:
            s.scale = payload.model_dump()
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
            if payload.action == "add":
                collection.append({"id": uuid.uuid4().hex, "geometry": payload.geometry, "label": payload.label, "attributes": payload.attributes})
            else:
                match = next((item for item in collection if item.get("id") == payload.object_id), None)
                if match is None: raise HTTPException(404, "Объект не найден")
                if payload.action == "delete": collection.remove(match)
                else: match.update({"geometry": payload.geometry, "label": payload.label, "attributes": payload.attributes})
            return s
        return store.mutate(change).model_dump()

    @app.post("/api/undo")
    async def undo() -> dict:
        if not store.history:
            raise HTTPException(409, "Нет изменения для отмены")
        store.state = store.history.pop()
        store.state.result = None; store.state.trace_confirmation = None; store.state.draft_version += 1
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
                and approval and report.get("source", {}).get("trace_sha256") == approval["trace_sha256"]):
            raise HTTPException(409, "Экспорт расчёта заблокирован: verified adapter не выдал результат")
        data = json.dumps(result, ensure_ascii=False, indent=2)
        headers = {"Content-Disposition": f'attachment; filename="placement.{format}"'}
        if format == "json": return Response(data, media_type="application/json", headers=headers)
        if format == "html": return HTMLResponse('<meta charset="utf-8"><pre>' + html.escape(data) + '</pre>', headers=headers)
        coords = [(float(p["x"]),float(p["y"])) for p in report["placement"]["selected"]]
        xs, ys = zip(*coords)
        circles = "".join(f'<circle cx="{x}" cy="{y}" r="0.15"/>' for x,y in coords)
        box = f"{min(xs)-1} {min(ys)-1} {max(xs)-min(xs)+2} {max(ys)-min(ys)+2}"
        return Response(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{box}"><title>Экспериментальные позиции, м</title><metadata>{html.escape(data)}</metadata>{circles}</svg>', media_type="image/svg+xml", headers=headers)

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
