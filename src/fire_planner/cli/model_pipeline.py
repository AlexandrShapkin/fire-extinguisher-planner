"""Shared, side-effect-free reviewed model construction for CLI commands."""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from fire_planner.cad.diagnostics import CadFailure
from fire_planner.cad.dxf_reader import read_dxf
from fire_planner.cad.fingerprint import SourceFingerprint
from fire_planner.cad.probe import SourceFormat, probe
from fire_planner.cad.scale_types import ScaleResolution, ScaleState
from fire_planner.geometry.block_flatten import flatten_inserts
from fire_planner.geometry.candidates import identify_proposal, obstacle_candidates
from fire_planner.geometry.doors import door_candidates
from fire_planner.geometry.dxf_primitives import extract_dxf_primitives
from fire_planner.geometry.pdf_primitives import extract_pdf_primitives
from fire_planner.geometry.raw_types import ReviewState, SourceId
from fire_planner.geometry.review import apply_review
from fire_planner.geometry.review_io import load_review
from fire_planner.geometry.manual_trace import apply_manual_trace
from fire_planner.geometry.rooms import reconstruct_rooms
from fire_planner.geometry.walls import wall_candidates
from fire_planner.model.building import RoomAttributes, build_building_model
from fire_planner.cad.diagnostics import Diagnostic, Severity
from fire_planner.geometry.raw_types import RoomCandidate
from fire_planner.geometry.rooms import reconstruct_rooms
from shapely.geometry import LineString
from shapely.ops import polygonize, unary_union


def _diag(v):
    return {"code": v.code, "severity": v.severity.value, "message": v.message,
            "entity_refs": list(v.entity_refs)}


def _load_attributes(path: Path | None, room_ids: set[str]):
    if path is None:
        return {}, []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise CadFailure("ATTRIBUTES_INVALID", "attributes JSON cannot be read") from exc
    if not isinstance(data, dict):
        raise CadFailure("ATTRIBUTES_INVALID", "attributes JSON must contain an object")
    result, diagnostics = {}, []
    for rid, raw in data.items():
        if not isinstance(rid, str) or not isinstance(raw, dict):
            raise CadFailure("ATTRIBUTES_INVALID", "each room attributes value must be an object")
        if rid not in room_ids:
            diagnostics.append(_diag(Diagnostic("ATTRIBUTES_UNKNOWN_ROOM", Severity.WARNING,
                                                "attributes reference an unknown room", (rid,))))
            continue
        classes = raw.get("fire_classes")
        if classes is not None and (not isinstance(classes, list) or
                                    not all(isinstance(value, str) for value in classes)):
            raise CadFailure("ATTRIBUTES_INVALID", "fire_classes must be a list of strings")
        result[rid] = RoomAttributes(tuple(classes or ()), raw.get("category"),
                                      raw.get("purpose"), raw.get("aupt"))
    return result, diagnostics


def _room_candidates(walls, doors, fallback):
    lines = [LineString((span.start, span.end)) for wall in walls for span in wall.spans]
    lines.extend(LineString((door.gap_start, door.gap_end)) for door in doors)
    polygons = sorted(polygonize(unary_union(lines)), key=lambda p: (p.bounds, p.area))
    if not polygons:
        return fallback
    return tuple(RoomCandidate(tuple(p.exterior.coords), p.area, (), ReviewState.PROPOSED)
                 for p in polygons if p.area > 0)


def build_metric_model(reviewed, *, scale, floor_id, source_sha256, attributes):
    return build_building_model(reviewed, scale=scale, floor_id=floor_id,
                                source_sha256=source_sha256, attributes=attributes)


def build_manual_model(trace, approval, *, floor_id="F1", attributes=None, source_path=None,
                       page=None, layout=None):
    """Build the existing metric model from an explicitly approved trace."""
    reviewed, scale, metadata = apply_manual_trace(
        Path(trace), Path(approval), source_path=Path(source_path) if source_path else None,
        page=page, layout=layout)
    if isinstance(attributes, (str, Path)):
        attributes, _ = _load_attributes(Path(attributes), set(reviewed.candidate_ids[0]))
    attributes = attributes or {}
    model = build_building_model(
        reviewed, scale=scale, floor_id=floor_id,
        source_sha256=metadata["source"]["sha256"], attributes=attributes,
    )
    return model, metadata, scale


def build_reviewed_model(path, *, review, metres_per_unit, attributes, layout=None, page=None):
    source = probe(Path(path))
    if source.format not in (SourceFormat.DXF, SourceFormat.PDF):
        raise CadFailure("SOURCE_FORMAT_UNSUPPORTED", "Model requires DXF or PDF")
    page = 1 if page is None else page
    sheet = layout or "Model"
    sid = SourceId(source.format, source.fingerprint.sha256,
                   f"page:{page}" if source.format is SourceFormat.PDF else sheet)
    if source.format is SourceFormat.DXF:
        doc = read_dxf(path)
        geometric = flatten_inserts(doc, layout_name=sheet, source=sid)
    else:
        import pdfplumber
        with pdfplumber.open(path) as pdf:
            if page < 1 or page > len(pdf.pages):
                raise CadFailure("PDF_PAGE_INVALID", "page is outside the document")
            geometric = extract_pdf_primitives(pdf.pages[page - 1],
                region_bbox=(0., 0., float(pdf.pages[page - 1].width), float(pdf.pages[page - 1].height)),
                source=sid)
    walls = wall_candidates(geometric.primitives, min_length=0, max_gap=0, angle_tolerance_deg=2)
    doors = door_candidates(walls, geometric.primitives, min_width=600.0, max_width=1500.0)
    reconstruction = reconstruct_rooms(walls, doors, snap_tolerance=0.0)
    rooms = _room_candidates(walls, doors, reconstruction.rooms)
    unresolved_loops = () if rooms and doors else reconstruction.unresolved_loops
    proposal = identify_proposal(rooms=rooms, walls=walls, doors=doors,
        obstacles=obstacle_candidates(geometric.primitives),
        unresolved_loops=unresolved_loops,
        source_sha256=source.fingerprint.sha256, sheet_ref=sid.sheet_ref)
    reviewed = apply_review(proposal, load_review(review))
    reviewed = replace(reviewed, walls=tuple(
        replace(w, review_state=ReviewState.CONFIRMED) for w in reviewed.walls))
    if metres_per_unit is None:
        raise CadFailure("SCALE_NOT_CONFIRMED", "A confirmed scale is required")
    if isinstance(attributes, (str, Path)):
        attributes, _ = _load_attributes(Path(attributes), set(reviewed.candidate_ids[0]))
    scale = ScaleResolution(ScaleState.CONFIRMED, metres_per_unit, (), ())
    return build_building_model(reviewed, scale=scale, floor_id="F1",
        source_sha256=source.fingerprint.sha256, attributes=attributes)
