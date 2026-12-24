"""Strict, provenance-preserving import of an explicitly reviewed trace."""
from __future__ import annotations

import hashlib
import json
import math
import os
import stat
from numbers import Real
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from shapely.geometry import LineString, Point
from shapely.errors import GEOSException
from pdfminer.psexceptions import PSException
from pdfplumber.utils.exceptions import MalformedPDFException, PdfminerException

from fire_planner.cad.diagnostics import CadFailure
from fire_planner.cad.dxf_reader import read_dxf
from fire_planner.cad.manual_scale import manual_evidence
from fire_planner.cad.probe import SourceFormat, probe
from fire_planner.cad.scale_types import ScaleResolution, ScaleState
from fire_planner.geometry.candidates import (
    IdentifiedDoor, IdentifiedObstacle, IdentifiedRoom, IdentifiedWall,
    ObstacleCandidate, ProposedGeometry,
)
from fire_planner.geometry.doors import DoorCandidate
from fire_planner.geometry.openings import (
    OPENING_KINDS, analyse_opening, opening_blocked_by_wall_or_obstacle,
)
from fire_planner.geometry.raw_types import (
    Confidence, Provenance, RawSegment, ReviewState, RoomCandidate,
)
from fire_planner.geometry.review import (
    GeometryReview, ReviewAction, ReviewDecision, ReviewedGeometry, apply_review,
)
from fire_planner.geometry.walls import WallCandidate


def _fail(message: str) -> None:
    raise CadFailure("MANUAL_TRACE_INVALID", message)


def _point(value: Any, field: str) -> tuple[float, float]:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        _fail(f"{field} must be a point")
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in value):
        _fail(f"{field} must contain finite numbers")
    return float(value[0]), float(value[1])


def _loop(value: Any, field: str) -> tuple[tuple[float, float], ...]:
    if not isinstance(value, list) or len(value) < 4:
        _fail(f"{field} must contain at least four points")
    result = tuple(_point(p, f"{field}[{i}]") for i, p in enumerate(value))
    if result[0] != result[-1]:
        _fail(f"{field} must be closed")
    return result


def _id(value: Any, kind: str) -> str:
    if not isinstance(value, str) or not value.startswith(kind + ":") or not value.strip():
        _fail(f"{kind} ids must be stable and prefixed")
    return value


def _provenance(source: dict[str, Any], entity: str) -> Provenance:
    fmt = SourceFormat(source["format"])
    sheet = f"page:{source['page']}" if fmt is SourceFormat.PDF else source["layout"]
    return Provenance(fmt, source["sha256"], sheet, entity, "manual-trace", (),
                      "manual-trace-v1", Confidence.EXACT)


def _read(path: Path) -> tuple[dict[str, Any], bytes]:
    try:
        raw = path.read_bytes()
        data = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise CadFailure("MANUAL_TRACE_INVALID", "trace JSON cannot be read") from exc
    if not isinstance(data, dict) or data.get("schema") != "manual-trace-v1":
        _fail("schema must be manual-trace-v1")
    return data, raw


def _approval(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise CadFailure("MANUAL_APPROVAL_INVALID", "approval JSON cannot be read") from exc
    if not isinstance(data, dict) or data.get("schema") != "manual-trace-approval-v1":
        raise CadFailure("MANUAL_APPROVAL_INVALID", "schema must be manual-trace-approval-v1")
    return data


def _validate_binding(source: dict[str, Any]) -> None:
    if any(not isinstance(source.get(k), str) or not source[k].strip()
           for k in ("sha256", "format", "coordinate_frame", "region_id")):
        _fail("source format, coordinate frame and region id are required")
    if source["format"] not in {f.value for f in SourceFormat if f is not SourceFormat.UNKNOWN}:
        _fail("source format is unsupported")
    page, layout = source.get("page"), source.get("layout")
    if source["format"] == SourceFormat.PDF.value:
        if layout is not None:
            _fail("PDF source must use page, not layout")
        if isinstance(page, bool) or not isinstance(page, int) or page < 1:
            _fail("PDF source page must be a positive integer")
    elif source["format"] == SourceFormat.DXF.value:
        if page is not None:
            _fail("DXF source must use layout, not page")
        if not isinstance(layout, str) or not layout.strip():
            _fail("DXF source layout must be non-empty")
    bbox = source.get("bbox")
    if (not isinstance(bbox, list) or len(bbox) != 4 or
            any(isinstance(v, bool) or not isinstance(v, Real) or not math.isfinite(v) for v in bbox) or
            bbox[0] >= bbox[2] or bbox[1] >= bbox[3]):
        _fail("source bbox must be a finite ordered rectangle")
    if isinstance(source.get("revision"), bool) or not isinstance(source.get("revision"), int) or source["revision"] < 0:
        _fail("source revision must be a non-negative integer")


def _verify_source_sheet(source: dict[str, Any], source_path: Path, *, page: int | None, layout: str | None) -> None:
    try:
        if not stat.S_ISREG(source_path.stat().st_mode):
            raise CadFailure("MANUAL_SOURCE_INVALID", "bound source must be a regular file")
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
        descriptor = os.open(source_path, flags)
        try:
            metadata = os.fstat(descriptor)
            if not stat.S_ISREG(metadata.st_mode):
                raise CadFailure("MANUAL_SOURCE_INVALID", "bound source must be a regular file")
            chunks = []
            while True:
                chunk = os.read(descriptor, 1024 * 1024)
                if not chunk:
                    break
                chunks.append(chunk)
            source_bytes = b"".join(chunks)
        finally:
            os.close(descriptor)
    except OSError as exc:
        raise CadFailure("MANUAL_SOURCE_INVALID", "bound source cannot be read") from exc
    try:
        # Close the snapshot before third-party readers probe it (notably on Windows).
        with TemporaryDirectory(prefix="manual-trace-") as temp_dir:
            snapshot_path = Path(temp_dir) / ("source" + source_path.suffix)
            snapshot_path.write_bytes(source_bytes)
            actual = probe(snapshot_path)
            if actual.fingerprint.sha256 != source["sha256"]:
                raise CadFailure("MANUAL_SOURCE_MISMATCH", "bound source SHA-256 differs from trace")
            if actual.format.value != source["format"]:
                raise CadFailure("MANUAL_SOURCE_MISMATCH", "bound source format differs from trace")
            bbox = tuple(source["bbox"])
            if actual.format is SourceFormat.PDF:
                try:
                    import pdfplumber
                    with pdfplumber.open(snapshot_path) as document:
                        selected = source["page"]
                        if selected > len(document.pages):
                            raise CadFailure("MANUAL_SOURCE_SHEET_INVALID", "trace page does not exist")
                        sheet = document.pages[selected - 1]
                        if not (0 <= bbox[0] < bbox[2] <= float(sheet.width) and
                                0 <= bbox[1] < bbox[3] <= float(sheet.height)):
                            raise CadFailure("MANUAL_SOURCE_SHEET_INVALID", "trace region is outside the source page")
                except CadFailure:
                    raise
                except (OSError, ValueError, IndexError, PSException, MalformedPDFException, PdfminerException) as exc:
                    raise CadFailure("MANUAL_SOURCE_INVALID", "bound PDF cannot be opened") from exc
            else:
                try:
                    names = {item.name for item in read_dxf(snapshot_path).layouts}
                except (OSError, ValueError, AttributeError) as exc:
                    raise CadFailure("MANUAL_SOURCE_INVALID", "bound DXF cannot be inspected") from exc
                if source["layout"] not in names:
                    raise CadFailure("MANUAL_SOURCE_SHEET_INVALID", "trace layout does not exist")
    except CadFailure:
        raise
    except (OSError, ValueError) as exc:
        raise CadFailure("MANUAL_SOURCE_INVALID", "bound source cannot be read or identified") from exc
    if page is not None and source.get("page") != page:
        raise CadFailure("MANUAL_BINDING_MISMATCH", "selected page differs from trace")
    if layout is not None and source.get("layout") != layout:
        raise CadFailure("MANUAL_BINDING_MISMATCH", "selected layout differs from trace")


def load_manual_trace(trace_path: Path, approval_path: Path, *, source_path: Path | None = None,
                      page: int | None = None, layout: str | None = None):
    trace, trace_bytes = _read(trace_path)
    approval = _approval(approval_path)
    source = trace.get("source")
    if not isinstance(source, dict):
        _fail("source binding is required")
    _validate_binding(source)
    digest = hashlib.sha256(trace_bytes).hexdigest()
    if approval.get("trace_sha256") != digest or approval.get("source_sha256") != source["sha256"]:
        raise CadFailure("MANUAL_BINDING_MISMATCH", "trace or source digest does not match approval")
    if any(approval.get(k) != source.get(k)
           for k in ("page", "layout", "coordinate_frame", "region_id", "bbox", "revision")):
        raise CadFailure("MANUAL_BINDING_MISMATCH", "page/layout/frame/region/revision binding mismatch")
    if not all(isinstance(approval.get(k), str) and approval[k].strip()
               for k in ("reviewer", "date", "scope_attestation")):
        raise CadFailure("MANUAL_APPROVAL_INVALID", "reviewer, date and scope attestation are required")
    if source_path is not None:
        _verify_source_sheet(source, Path(source_path), page=page, layout=layout)
    p = _provenance(source, "manual-trace")
    rooms, walls, doors, obstacles, objects = [], [], [], [], []
    for item in trace.get("rooms", []):
        rid = _id(item.get("id"), "room")
        shell = _loop(item.get("shell"), rid)
        holes = tuple(_loop(h, rid + ".hole") for h in item.get("holes", []))
        rooms.append(IdentifiedRoom(rid, RoomCandidate(shell, 0.0, (rid,), ReviewState.PROPOSED, holes)))
        objects.append(("room", rid))
    for item in trace.get("walls", []):
        wid = _id(item.get("id"), "wall")
        spans = tuple(RawSegment(_point(s[0], wid), _point(s[1], wid), p) for s in item.get("spans", []))
        if not spans:
            spans = (RawSegment(_point(item.get("start"), wid), _point(item.get("end"), wid), p),)
        walls.append(IdentifiedWall(wid, WallCandidate(spans[0], spans, "line", (wid,), ReviewState.PROPOSED)))
        objects.append(("wall", wid))
    from shapely.geometry import Polygon
    room_polys = {}
    for room in rooms:
        try:
            room_poly = Polygon(room.value.loop, room.value.holes)
        except (GEOSException, ValueError) as exc:
            raise CadFailure("MANUAL_TRACE_INVALID", f"{room.candidate_id} polygon is invalid") from exc
        if not room_poly.is_valid or not room_poly.is_simple or room_poly.area <= 0:
            raise CadFailure("MANUAL_TRACE_INVALID", f"{room.candidate_id} polygon is invalid")
        room_polys[room.candidate_id] = room_poly
    wall_lines = []
    for wall in walls:
        for span in wall.value.spans:
            line = LineString((span.start, span.end))
            wall_lines.append(line)
            for room in rooms:
                polygon = room_polys[room.candidate_id]
                try:
                    interior = polygon.intersection(line).difference(polygon.boundary)
                except (GEOSException, ValueError) as exc:
                    raise CadFailure("MANUAL_TRACE_INVALID", f"{room.candidate_id} polygon is invalid") from exc
                if interior.length > 0.0:
                    raise CadFailure("MANUAL_WALL_INTERIOR_BLOCKING",
                                     f"{wall.candidate_id} crosses {room.candidate_id} interior")
    obstacle_geoms = []
    for item in trace.get("obstacles", []):
        oid = _id(item.get("id"), "obstacle")
        raw_loop = item.get("shell", item.get("points"))
        if raw_loop is not None:
            if not isinstance(raw_loop, list) or len(raw_loop) < 3:
                _fail(f"{oid} polygon requires at least three points")
            values = [_point(p, f"{oid}.shell[{index}]") for index, p in enumerate(raw_loop)]
            if len(values) >= 2 and values[0] == values[-1]:
                values = values[:-1]
            if len(values) < 3 or len(set(values)) < 3:
                _fail(f"{oid} polygon requires at least three distinct points")
            loop = tuple(values + [values[0]])
            try:
                polygon = Polygon(loop)
                if not polygon.is_valid or not polygon.is_simple or polygon.area <= 0:
                    _fail(f"{oid} polygon must be valid and non-self-intersecting")
            except (GEOSException, ValueError) as exc:
                raise CadFailure("MANUAL_TRACE_INVALID", f"{oid} polygon is invalid") from exc
            obstacle_geoms.append(polygon)
            obstacles.append(IdentifiedObstacle(oid, ObstacleCandidate(loop, (oid,))))
        else:
            bbox = item.get("bbox")
            if (not isinstance(bbox, list) or len(bbox) != 4 or
                    any(isinstance(v, bool) or not isinstance(v, Real) or not math.isfinite(v) for v in bbox) or
                    bbox[0] >= bbox[2] or bbox[1] >= bbox[3]):
                _fail(f"{oid} must have a finite ordered rectangular bbox or polygon shell")
            obstacle_geoms.append(__import__("shapely").geometry.box(*map(float, bbox)))
            obstacles.append(IdentifiedObstacle(oid, tuple(float(v) for v in bbox)))
        objects.append(("obstacle", oid))
    for item in trace.get("doors", []):
        did = _id(item.get("id"), "door")
        start, end = _point(item.get("gap_start"), did), _point(item.get("gap_end"), did)
        width = item.get("width")
        if start == end:
            _fail(f"{did} gap endpoints must differ")
        if isinstance(width, bool) or not isinstance(width, Real) or not math.isfinite(width) or width <= 0:
            _fail(f"{did} width must be finite and positive")
        kind = item.get("opening_kind", "internal")
        if kind not in OPENING_KINDS:
            _fail(f"{did} opening_kind is invalid")
        geometry = analyse_opening(room_polys, start, end, opening_kind=kind, tolerance=1e-6)
        if geometry is None:
            _fail(f"{did} must identify exactly two internal rooms or one explicit external-exit room")
        explicit = item.get("room_ids")
        if explicit is not None:
            if (not isinstance(explicit, list) or not all(isinstance(r, str) for r in explicit)
                    or len(explicit) != len(geometry.room_ids)
                    or set(explicit) != set(geometry.room_ids)):
                _fail(f"{did} room_ids do not match unambiguous geometry adjacency")
        if opening_blocked_by_wall_or_obstacle(start, end, walls=tuple(wall_lines),
                                               obstacles=tuple(obstacle_geoms)):
            raise CadFailure("MANUAL_DOOR_BLOCKED", f"{did} overlaps a wall or obstacle")
        doors.append(IdentifiedDoor(did, DoorCandidate(
            start, end, width, (did,), ReviewState.PROPOSED,
            geometry.room_ids, geometry.opening_kind)))
        objects.append(("door", did))
    loops = tuple(_loop(v, "unresolved") for v in trace.get("unresolved_loops", []))
    sheet = f"page:{source['page']}" if source["format"] == "pdf" else source["layout"]
    proposal = ProposedGeometry(tuple(rooms), tuple(walls), tuple(doors), tuple(obstacles), loops,
                                source["sha256"], sheet, source["revision"])
    decisions = approval.get("decisions")
    if not isinstance(decisions, dict) or set(decisions) != {i for _, i in objects}:
        raise CadFailure("MANUAL_APPROVAL_INVALID", "every traced object needs one decision")
    review_decisions = []
    for kind, oid in objects:
        if decisions[oid] != "confirm":
            raise CadFailure("MANUAL_APPROVAL_INVALID", f"{oid} is not explicitly confirmed")
        review_decisions.append(ReviewDecision(kind, oid, ReviewAction.CONFIRM, None, "manual trace",
                                               approval["reviewer"], approval["date"]))
    review = GeometryReview("geometry-review-v1", source["sha256"], source["revision"], tuple(review_decisions))
    scale = trace.get("scale")
    true_length = scale.get("true_length_m") if isinstance(scale, dict) else None
    if not isinstance(scale, dict) or scale.get("uniform_scale_attested") is not True:
        raise CadFailure("SCALE_NOT_CONFIRMED", "uniform scale attestation is required")
    if isinstance(true_length, bool) or not isinstance(true_length, Real) or not math.isfinite(true_length) or true_length <= 0:
        raise CadFailure("SCALE_NOT_CONFIRMED", "true_length_m must be finite and positive")
    evidence = manual_evidence(f"trace:{digest}", _point(scale.get("start"), "scale.start"),
                               _point(scale.get("end"), "scale.end"), true_length)
    resolution = ScaleResolution(ScaleState.CONFIRMED, evidence.factor, (evidence,), ())
    return proposal, review, resolution, {"trace_sha256": digest, "source": source, "approval": approval}


def apply_manual_trace(trace_path: Path, approval_path: Path, *, source_path: Path | None = None,
                       page: int | None = None, layout: str | None = None):
    proposal, review, scale, metadata = load_manual_trace(
        trace_path, approval_path, source_path=source_path, page=page, layout=layout)
    return apply_review(proposal, review), scale, metadata
