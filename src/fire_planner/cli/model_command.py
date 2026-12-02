"""Reviewed source geometry to metric model and optional route."""
from __future__ import annotations

import json
import os
import sys
from dataclasses import replace
from pathlib import Path
from tempfile import NamedTemporaryFile

import pdfplumber
from shapely.geometry import LineString
from shapely.ops import polygonize, unary_union

from fire_planner.cad.diagnostics import CadFailure, Diagnostic, Severity
from fire_planner.cad.dxf_reader import read_dxf
from fire_planner.cad.fingerprint import SourceFingerprint
from fire_planner.cad.probe import SourceFormat, probe
from fire_planner.cad.scale_types import ScaleResolution, ScaleState
from fire_planner.geometry.block_flatten import flatten_inserts
from fire_planner.geometry.candidates import identify_proposal, obstacle_candidates
from fire_planner.geometry.doors import door_candidates
from fire_planner.geometry.dxf_primitives import extract_dxf_primitives
from fire_planner.geometry.pdf_primitives import extract_pdf_primitives
from fire_planner.geometry.raw_types import ReviewState, RoomCandidate, SourceId
from fire_planner.geometry.review import apply_review
from fire_planner.geometry.review_io import load_review
from fire_planner.geometry.rooms import reconstruct_rooms
from fire_planner.geometry.walls import wall_candidates
from fire_planner.cli.geometry_command import render_svg
from fire_planner.model.building import RoomAttributes, build_building_model
from fire_planner.model.validation import validate_model
from fire_planner.routing.graph import build_graph, domain_from_model
from fire_planner.routing.routes import route


def _fp(v: SourceFingerprint):
    return {"sha256": v.sha256, "size_bytes": v.size_bytes}


def _diag(v):
    return {"code": v.code, "severity": v.severity.value, "message": v.message,
            "entity_refs": list(v.entity_refs)}


def _point(v):
    if v is None:
        return None
    try:
        x, y = (float(i) for i in v)
        return x, y
    except (TypeError, ValueError):
        raise CadFailure("ROUTE_ARGUMENTS_INVALID", "route points must be X,Y")


def _load_attributes(path: Path | None, room_ids: set[str]) -> tuple[dict[str, RoomAttributes], list[dict]]:
    if path is None:
        return {}, []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise CadFailure("ATTRIBUTES_INVALID", "attributes JSON cannot be read") from exc
    if not isinstance(data, dict):
        raise CadFailure("ATTRIBUTES_INVALID", "attributes JSON must contain an object")
    result: dict[str, RoomAttributes] = {}
    diagnostics: list[dict] = []
    for rid, raw in data.items():
        if not isinstance(rid, str) or not isinstance(raw, dict):
            raise CadFailure("ATTRIBUTES_INVALID", "each room attributes value must be an object")
        if rid not in room_ids:
            diagnostics.append(_diag(Diagnostic("ATTRIBUTES_UNKNOWN_ROOM", Severity.WARNING,
                                                "attributes reference an unknown room", (rid,))))
            continue
        allowed = {"fire_classes", "category", "purpose", "aupt"}
        unknown = set(raw) - allowed
        if unknown:
            diagnostics.append(_diag(Diagnostic("ATTRIBUTES_UNKNOWN_FIELD", Severity.WARNING,
                                                "unknown room attribute field", tuple(sorted(unknown)))))
        classes = raw.get("fire_classes")
        if classes is not None and (not isinstance(classes, list) or
                                    not all(isinstance(value, str) for value in classes)):
            raise CadFailure("ATTRIBUTES_INVALID", "fire_classes must be a list of strings")
        for field in ("category", "purpose"):
            if field in raw and raw[field] is not None and not isinstance(raw[field], str):
                raise CadFailure("ATTRIBUTES_INVALID", f"{field} must be a string or null")
        if "aupt" in raw and raw["aupt"] is not None and not isinstance(raw["aupt"], bool):
            raise CadFailure("ATTRIBUTES_INVALID", "aupt must be a boolean or null")
        result[rid] = RoomAttributes(tuple(classes or ()), raw.get("category"),
                                      raw.get("purpose"), raw.get("aupt"))
    return result, diagnostics


def _write_svg(path, source, primitives, walls, doors, rooms, unresolved, route_result=None):
    if path.resolve() == source.resolve() or (path.exists() and os.path.samefile(path, source)):
        raise CadFailure("SVG_DESTINATION_IS_SOURCE", "refusing to overwrite the source with the preview")
    text = render_svg(primitives=primitives, walls=walls, doors=doors, rooms=rooms,
                      unresolved_loops=unresolved, title="model preview")
    if route_result and route_result.reachable:
        pts = " ".join(f"{p[0]:.6g},{p[1]:.6g}" for p in route_result.path)
        text = text.replace("</g>\n</svg>", f'<g id="route" class="route"><polyline points="{pts}"/></g>\n</g>\n</svg>')
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as tmp:
        tmp.write(text)
        name = tmp.name
    os.replace(name, path)


def _room_candidates(walls, doors, fallback):
    """Close reviewed openings for room topology while retaining door evidence."""
    lines = [LineString((span.start, span.end)) for wall in walls for span in wall.spans]
    lines.extend(LineString((door.gap_start, door.gap_end)) for door in doors)
    polygons = sorted(polygonize(unary_union(lines)), key=lambda p: (p.bounds, p.area))
    if not polygons:
        return fallback
    return tuple(RoomCandidate(tuple(p.exterior.coords), p.area, (), ReviewState.PROPOSED)
                 for p in polygons if p.area > 0)


def run_model(path: Path, *, review=None, metres_per_unit=None, floor_id="F1",
              route_from=None, route_to=None, svg=None, layout=None, page=None,
              min_door_width=600.0, max_door_width=1500.0, snap_tolerance=0.0,
              max_primitives=200, attributes_json=None) -> int:
    try:
        if (route_from is None) != (route_to is None):
            raise CadFailure("ROUTE_ARGUMENTS_INCOMPLETE", "route-from and route-to must be supplied together")
        source = probe(path)
        if source.format not in (SourceFormat.DXF, SourceFormat.PDF):
            raise CadFailure("SOURCE_FORMAT_UNSUPPORTED", "Model requires DXF or PDF")
        page = 1 if page is None else page
        sheet = layout or "Model"
        sid = SourceId(source.format, source.fingerprint.sha256,
                       f"page:{page}" if source.format is SourceFormat.PDF else sheet)
        if source.format is SourceFormat.DXF:
            doc = read_dxf(path)
            inventory = extract_dxf_primitives(doc, layout_name=sheet, source=sid)
            geometric = flatten_inserts(doc, layout_name=sheet, source=sid)
        else:
            with pdfplumber.open(path) as pdf:
                if page < 1 or page > len(pdf.pages):
                    raise CadFailure("PDF_PAGE_INVALID", "page is outside the document")
                geometric = extract_pdf_primitives(pdf.pages[page - 1],
                                                    region_bbox=(0., 0., float(pdf.pages[page - 1].width),
                                                                 float(pdf.pages[page - 1].height)), source=sid)
            inventory = geometric
            sheet = f"page:{page}"
        walls = wall_candidates(geometric.primitives, min_length=0, max_gap=0, angle_tolerance_deg=2)
        doors = door_candidates(walls, geometric.primitives, min_width=min_door_width, max_width=max_door_width)
        reconstruction = reconstruct_rooms(walls, doors, snap_tolerance=snap_tolerance)
        rooms = _room_candidates(walls, doors, reconstruction.rooms)
        unresolved_loops = () if rooms and doors else reconstruction.unresolved_loops
        obstacles = obstacle_candidates(geometric.primitives)
        proposal = identify_proposal(rooms=rooms, walls=walls, doors=doors,
                                     obstacles=obstacles, unresolved_loops=unresolved_loops,
                                     source_sha256=source.fingerprint.sha256, sheet_ref=sid.sheet_ref)
        groups = {"rooms": [x.candidate_id for x in proposal.rooms],
                  "walls": [x.candidate_id for x in proposal.walls],
                  "doors": [x.candidate_id for x in proposal.doors],
                  "obstacles": [x.candidate_id for x in proposal.obstacles]}
        base = {"command": "model", "format": source.format.value, "sheet": sid.sheet_ref,
                "fingerprint": _fp(source.fingerprint), "candidates": {
                    "counts": {k: len(v) for k, v in groups.items()}, "ids": {k: v[:max_primitives] for k, v in groups.items()}},
                "review": {"revision": 0, "applied": False, "rejected": []},
                "model": None, "readiness": {"geometry": False, "routing": False, "normative": False},
                "issues": [], "route": None, "diagnostics": [_diag(d) for d in geometric.diagnostics]}
        if review is None:
            base["status"] = "review_required"
            print(json.dumps(base, sort_keys=True, allow_nan=False, ensure_ascii=False))
            return 2
        reviewed = apply_review(proposal, load_review(review))
        # Walls are display evidence; room and portal decisions are the
        # topology-bearing review records required by this command.
        reviewed = replace(reviewed, walls=tuple(
            replace(w, review_state=ReviewState.CONFIRMED) for w in reviewed.walls))
        base["review"] = {"revision": reviewed.revision, "applied": True, "rejected": list(reviewed.rejected_ids)}
        attributes, attribute_diagnostics = _load_attributes(attributes_json, set(groups["rooms"]))
        base["diagnostics"].extend(attribute_diagnostics)
        if metres_per_unit is None:
            base["status"] = "scale_required"
            print(json.dumps(base, sort_keys=True, allow_nan=False, ensure_ascii=False))
            return 2
        scale = ScaleResolution(ScaleState.CONFIRMED, metres_per_unit, (), (
            Diagnostic("SCALE_OPERATOR_CONFIRMED", Severity.INFO, "operator supplied metres per unit"),))
        model = build_building_model(reviewed, scale=scale, floor_id=floor_id,
                                     source_sha256=source.fingerprint.sha256, attributes=attributes)
        report = validate_model(model)
        base["model"] = {"schema_version": model.schema_version, "revision": model.revision,
                         "floor": floor_id, "counts": {"rooms": len(model.rooms), "walls": len(model.walls),
                         "doors": len(model.doors), "obstacles": len(model.obstacles)},
                         "rooms": [{"room_id": r.room_id, "area_m2": r.area_m2, "holes": len(r.holes_m),
                                    "attributes": {"fire_classes": list(r.attributes.fire_classes),
                                                  "category": r.attributes.category,
                                                  "purpose": r.attributes.purpose,
                                                  "aupt": r.attributes.aupt}}
                                   for r in model.rooms],
                         "attributes_applied": len(attributes)}
        base["readiness"] = {"geometry": report.geometry_ready, "routing": report.routing_ready,
                             "normative": report.normative_ready}
        base["issues"] = [{"code": i.code, "message": i.message, "stage": i.stage,
                           "related_object_ids": list(i.related_object_ids)} for i in report.issues]
        result = None
        if route_from is not None:
            start, end = _point(route_from), _point(route_to)
            result = route(build_graph(model), domain_from_model(model),
                           (start[0] * metres_per_unit, start[1] * metres_per_unit),
                           (end[0] * metres_per_unit, end[1] * metres_per_unit))
            base["route"] = {"reachable": result.reachable, "length_m": result.length_m,
                             "path": [list(p) for p in result.path], "reason": result.reason,
                             "checked_segments": [[list(a), list(b), length] for a, b, length in result.checked_segments]}
        if svg:
            _write_svg(Path(svg), path, geometric.primitives, walls, doors, reconstruction.rooms,
                       reconstruction.unresolved_loops, result)
        base["status"] = "model_ready" if report.geometry_ready and (result is None or result.reachable) else "model_partial"
        print(json.dumps(base, sort_keys=True, allow_nan=False, ensure_ascii=False))
        return 0 if base["status"] == "model_ready" else 2
    except CadFailure as failure:
        print(json.dumps({"code": failure.code, "message": failure.message},
                         sort_keys=True, ensure_ascii=False), file=sys.stderr)
        return 1
