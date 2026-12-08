"""Reviewed source geometry to metric model and optional route."""
from __future__ import annotations

import json
import os
import sys
import time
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
from fire_planner.model.building import RoomAttributes
from fire_planner.model.validation import validate_model
from fire_planner.routing.graph import build_graph, domain_from_model
from fire_planner.routing.routes import route
from fire_planner.cli.model_pipeline import (
    _load_attributes, _room_candidates, build_metric_model, build_manual_model,
)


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


def run_model(path: Path, *, review=None, metres_per_unit=None, floor_id="F1",
              route_from=None, route_to=None, svg=None, layout=None, page=None,
              min_door_width=600.0, max_door_width=1500.0, snap_tolerance=0.0,
              max_primitives=200, attributes_json=None, trace=None, trace_review=None) -> int:
    started = time.perf_counter()
    try:
        if (route_from is None) != (route_to is None):
            raise CadFailure("ROUTE_ARGUMENTS_INCOMPLETE", "route-from and route-to must be supplied together")
        if (trace is None) != (trace_review is None):
            raise CadFailure("MANUAL_TRACE_ARGUMENTS_INCOMPLETE", "trace and trace-review must be supplied together")
        if trace is not None:
            if review is not None or metres_per_unit is not None:
                raise CadFailure("MANUAL_TRACE_ARGUMENTS_CONFLICT", "manual trace supplies review and scale")
            model, metadata, scale = build_manual_model(
                trace, trace_review, floor_id=floor_id, attributes=attributes_json,
                source_path=path, page=page, layout=layout)
            report = validate_model(model)
            base = {"command": "model", "format": "manual-trace", "sheet": metadata["source"].get("page") and f"page:{metadata['source']['page']}" or metadata["source"].get("layout"),
                    "fingerprint": {"sha256": metadata["source"]["sha256"]}, "model": model.to_dict(),
                    "readiness": {"geometry": report.geometry_ready, "routing": report.routing_ready, "normative": False},
                    "issues": [{"code": i.code, "message": i.message, "stage": i.stage,
                                "related_object_ids": list(i.related_object_ids)} for i in report.issues],
                    "report": {"schema_version": "research-report-v1", "normative_compliance": False,
                               "experimental_placement": False, "source": metadata["source"],
                               "scale": {"state": scale.state.value, "metres_per_unit": scale.metres_per_unit},
                               "trace_sha256": metadata["trace_sha256"]}}
            if route_from is not None:
                graph, domain = build_graph(model), domain_from_model(model)
                result = route(graph, domain, (route_from[0] * scale.metres_per_unit, route_from[1] * scale.metres_per_unit),
                               (route_to[0] * scale.metres_per_unit, route_to[1] * scale.metres_per_unit))
                base["route"] = {"reachable": result.reachable, "length_m": result.length_m,
                                 "path": [list(p) for p in result.path], "reason": result.reason}
                if not result.reachable:
                    base["readiness"]["routing"] = False
            ready = base["readiness"]["geometry"] and base["readiness"]["routing"]
            base["status"] = "model_ready" if ready else "model_partial"
            print(json.dumps(base, sort_keys=True, allow_nan=False, ensure_ascii=False))
            return 0 if ready else 2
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
        def research_report(*, revision=0, scale_state="UNCONFIRMED", scale_value=None,
                            attributes=0, normative=False, verification="candidate",
                            profiles=(), placement=None, routes=(), valid=False, issues=()):
            return {
                "schema_version": "research-report-v1", "model_revision": revision,
                "source": {"sha256": source.fingerprint.sha256, "size_bytes": source.fingerprint.size_bytes,
                           "format": source.format.value, "sheet": sid.sheet_ref},
                "scale": {"metres_per_unit": scale_value, "state": scale_state},
                "attributes_applied": attributes,
                "rules": {"bundle_id": "candidate", "bundle_hash": "", "verification": verification,
                          "verification_state": verification, "normative_authorized": normative},
                "profiles": list(profiles), "constraints": {"applied": [], "verified": [], "experimental": [], "rejected": []},
                "placement": placement or {"selected": [], "uncovered": [], "objective": None, "optimality": None},
                "routes": list(routes), "verification": {"valid": valid, "issues": list(issues)},
                "runtime_s": time.perf_counter() - started,
                "parameters": {"spacing": None, "margin": None, "max_distance": None,
                               "min_per_floor": None, "max_primitives": max_primitives},
                "limitations": ["sampled coverage only", "experimental placement validity",
                                "no normative compliance unless authorized", "intra-room detours are visibility-based",
                                "no whole-area proof"],
                "sampled_coverage": True, "experimental_placement": True,
                "normative_compliance": normative,
            }
        base["report"] = research_report()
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
            base["report"] = research_report(scale_state="REQUIRED", verification="candidate")
            base["status"] = "scale_required"
            print(json.dumps(base, sort_keys=True, allow_nan=False, ensure_ascii=False))
            return 2
        scale = ScaleResolution(ScaleState.CONFIRMED, metres_per_unit, (), (
            Diagnostic("SCALE_OPERATOR_CONFIRMED", Severity.INFO, "operator supplied metres per unit"),))
        model = build_metric_model(reviewed, scale=scale, floor_id=floor_id,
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
        base["report"] = research_report(revision=model.revision, scale_state=scale.state.value,
            scale_value=metres_per_unit, attributes=len(attributes), valid=report.geometry_ready,
            issues=base["issues"])
        result = None
        if route_from is not None:
            start, end = _point(route_from), _point(route_to)
            result = route(build_graph(model), domain_from_model(model),
                           (start[0] * metres_per_unit, start[1] * metres_per_unit),
                           (end[0] * metres_per_unit, end[1] * metres_per_unit))
            base["route"] = {"reachable": result.reachable, "length_m": result.length_m,
                             "path": [list(p) for p in result.path], "reason": result.reason,
                             "checked_segments": [[list(a), list(b), length] for a, b, length in result.checked_segments]}
            base["report"]["routes"] = [{"from": list(route_from), "to": list(route_to),
                                         "checked_segments": base["route"]["checked_segments"]}]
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
