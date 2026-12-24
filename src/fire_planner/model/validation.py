"""Deterministic readiness checks; none of them authorizes a door or edits a model."""
from dataclasses import dataclass
from itertools import combinations
from math import isfinite

from shapely.errors import GEOSException
from shapely.geometry import LineString, Point, Polygon

from fire_planner.geometry.openings import (
    OPENING_KINDS, analyse_opening, opening_blocked_by_wall_or_obstacle,
)
from .building import BuildingModel


@dataclass(frozen=True)
class Issue:
    issue_id: str
    code: str
    message: str
    related_object_ids: tuple[str, ...]
    stage: str
    fix: str


@dataclass(frozen=True)
class ValidationReport:
    model_revision: int
    geometry_ready: bool
    routing_ready: bool
    normative_ready: bool
    issues: tuple[Issue, ...]


_RULES = {
    "INVALID_POLYGON": ("geometry", "Invalid polygon", "Review the shell and holes"),
    "ROOM_OVERLAP_UNINTENDED": ("geometry", "Room interiors overlap", "Review both room boundaries"),
    "INCONSISTENT_UNITS": ("geometry", "Invalid metric values", "Check coordinates and scale"),
    "DOOR_NOT_ADJACENT": ("routing", "Door lacks two adjacent rooms", "Review both gap endpoints"),
    "DOOR_BLOCKED": ("routing", "Door opening is blocked by a wall or obstacle", "Remove the blocking geometry or move the opening"),
    "DOOR_KIND_INVALID": ("routing", "Door opening kind is invalid", "Use an internal opening or explicit external exit"),
    "UNRESOLVED_BOUNDARY": ("geometry", "Open boundary remains", "Resolve the boundary"),
    "STALE_REVISION": ("geometry", "Revision is not confirmed", "Review the current revision"),
    "MISSING_ATTRIBUTE_NORMATIVE": ("normative", "Missing room attributes", "Supply classes, category and purpose"),
}


def validate_model(model: BuildingModel) -> ValidationReport:
    issues = set()

    def add(code, *refs):
        refs = tuple(sorted(refs))
        stage, message, fix = _RULES[code]
        issues.add(Issue(f"{code}:{'|'.join(refs)}", code, message, refs, stage, fix))

    def polygon(ref, shell, holes, area):
        finite_coords = all(isfinite(n) for ring in (shell, *holes) for p in ring for n in p)
        if not finite_coords or not isfinite(area):
            add("INCONSISTENT_UNITS", ref)
        if finite_coords:
            try:
                poly = Polygon(shell, holes)
                if not isfinite(poly.area):
                    add("INCONSISTENT_UNITS", ref)
                elif poly.is_valid and poly.area > 0:
                    return poly
            except (GEOSException, ValueError):
                pass
        add("INVALID_POLYGON", ref)
        return None

    floor = model.floor
    if model.revision <= 0 or floor.model_status != "confirmed":
        add("STALE_REVISION", floor.floor_id)
    if not isfinite(floor.scale_metres_per_unit) or floor.scale_metres_per_unit <= 0:
        add("INCONSISTENT_UNITS", floor.floor_id)
    polys = {}
    for r in model.rooms:
        p = polygon(r.room_id, r.loop_m, r.holes_m, r.area_m2)
        if p is not None:
            polys[r.room_id] = p
        a = r.attributes
        if not (a.fire_classes and a.category and a.purpose):
            add("MISSING_ATTRIBUTE_NORMATIVE", r.room_id)
    if polys and len(polys) == len(model.rooms) and all(p.area < 1e-9 for p in polys.values()):
        add("INCONSISTENT_UNITS", floor.floor_id)
    for (a, pa), (b, pb) in combinations(polys.items(), 2):
        if pa.intersection(pb).area > 0:
            add("ROOM_OVERLAP_UNINTENDED", a, b)
    obstacle_polys = []
    for o in model.obstacles:
        polygon(o.obstacle_id, o.loop_m, (), o.area_m2)
        if all(isfinite(n) for point in o.loop_m for n in point):
            try:
                op = Polygon(o.loop_m)
                if op.is_valid and op.area > 0:
                    obstacle_polys.append(op)
            except (GEOSException, ValueError):
                pass
    wall_lines = []
    for w in model.walls:
        if not all(map(isfinite, (*w.start_m, *w.end_m))) or w.start_m == w.end_m:
            add("INCONSISTENT_UNITS", w.wall_id)
        else:
            wall_lines.append(LineString((w.start_m, w.end_m)))
    for d in model.doors:
        if not all(map(isfinite, (*d.gap_start_m, *d.gap_end_m, d.width_m))) or d.width_m <= 0:
            add("INCONSISTENT_UNITS", d.door_id)
            add("DOOR_NOT_ADJACENT", d.door_id)
            continue
        kind = getattr(d, "opening_kind", "internal")
        if kind not in OPENING_KINDS:
            add("DOOR_KIND_INVALID", d.door_id)
            add("DOOR_NOT_ADJACENT", d.door_id)
            continue
        geometry = analyse_opening(polys, d.gap_start_m, d.gap_end_m,
                                   opening_kind=kind, tolerance=1e-6)
        if geometry is None or len(geometry.room_ids) != (2 if kind == "internal" else 1):
            add("DOOR_NOT_ADJACENT", d.door_id)
            continue
        if kind == "internal":
            if d.room_from is not None or d.room_to is not None:
                explicit = [r for r in (d.room_from, d.room_to) if r is not None]
                if (len(explicit) != 2 or len(set(explicit)) != 2
                        or set(explicit) != set(geometry.room_ids)):
                    add("DOOR_NOT_ADJACENT", d.door_id)
        else:
            if (d.room_to is not None
                    or (d.room_from is not None and d.room_from != geometry.room_ids[0])):
                add("DOOR_NOT_ADJACENT", d.door_id)
        if opening_blocked_by_wall_or_obstacle(
                d.gap_start_m, d.gap_end_m, walls=tuple(wall_lines),
                obstacles=tuple(obstacle_polys)):
            add("DOOR_BLOCKED", d.door_id)
    for diag in model.diagnostics:
        if diag.code == "UNRESOLVED_BOUNDARY":
            add(diag.code, *diag.entity_refs)

    stages = {i.stage for i in issues}
    geometry = "geometry" not in stages
    routing = geometry and "routing" not in stages
    return ValidationReport(model.revision, geometry, routing, routing and "normative" not in stages,
                            tuple(sorted(issues, key=lambda i: (i.code, i.issue_id))))
