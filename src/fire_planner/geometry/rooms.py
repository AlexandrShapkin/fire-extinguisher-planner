"""Reconstruct proposed faces in source units, never automatically closing dangles.

Door candidates do not alter topology. Only an explicit positive precision
grid may snap coordinates; its spacing is not a pairwise distance threshold.
Invalid parameters are typed operational failures, not ``ValueError``.
"""
import math
from collections.abc import Sequence

import shapely
from shapely.geometry import LineString, MultiLineString, Polygon
from shapely.ops import linemerge, polygonize, unary_union

from fire_planner.cad.diagnostics import CadFailure, Diagnostic, Severity
from fire_planner.cad.scale_types import ScaleResolution, ScaleState
from .doors import DoorCandidate
from .raw_types import ReviewState, RoomCandidate, RoomReconstructionResult
from .walls import source_frame


def _frame_faces(walls, tolerance, rooms, unresolved, diagnostics):
    # Retain original span identity alongside the edge used for polygonization.
    pairs = []
    for w in walls:
        for span in w.spans:
            edge = LineString((span.start, span.end))
            if tolerance:
                edge = shapely.set_precision(edge, grid_size=tolerance)
            pairs.append((span, edge))
    merged = unary_union([edge for _, edge in pairs])
    faces = [p.normalize() for p in polygonize(merged)]
    # Polygonize emits the disk of a nested ring as well as the surrounding
    # annulus. Use even/odd nesting so islands remain holes, not extra rooms.
    islands = [Polygon(r) for p in faces for r in p.interiors]
    boundaries = []
    for p in faces:
        if p.area <= 0:
            diagnostics.append(Diagnostic("ROOM_DEGENERATE", Severity.WARNING, "Discarded zero-area face"))
            continue
        if sum(island.contains(p.representative_point()) for island in islands) % 2:
            continue
        boundaries.append(p.boundary)
        xmin, ymin, xmax, ymax = p.bounds
        epsilon = 1e-9 * max(1., math.hypot(xmax-xmin, ymax-ymin))
        refs = set()
        for span, edge in pairs:
            if span.provenance.entity_ref and p.boundary.intersection(edge).length > epsilon:
                refs.add(span.provenance.entity_ref)
        rooms.append(RoomCandidate(tuple(p.exterior.coords), p.area, tuple(sorted(refs)),
                                   ReviewState.PROPOSED, tuple(tuple(r.coords) for r in p.interiors)))
    remainder = merged.difference(unary_union(boundaries))
    if not remainder.is_empty:
        paths = linemerge(remainder) if isinstance(remainder, MultiLineString) else remainder
        unresolved.extend(tuple(line.normalize().coords) for line in shapely.get_parts(paths)
                          if isinstance(line, LineString) and line.length > 0)


def reconstruct_rooms(walls, doors, *, snap_tolerance: float,
                      scale: ScaleResolution | None = None) -> RoomReconstructionResult:
    """Source-unit area is not metric area. Even a confirmed scale is not applied here."""
    if not math.isfinite(snap_tolerance) or snap_tolerance < 0:
        raise CadFailure("ROOM_PARAMETER_INVALID", "snap_tolerance must be finite and non-negative")
    if not isinstance(doors, Sequence) or isinstance(doors, (str, bytes)) or not all(isinstance(d, DoorCandidate) for d in doors):
        raise CadFailure("ROOM_PARAMETER_INVALID", "expected a sequence of DoorCandidate")
    by_frame = {}
    for w in walls:
        by_frame.setdefault(source_frame(w.segment.provenance), []).append(w)
    rooms, unresolved, diagnostics = [], [], []
    if snap_tolerance:
        diagnostics.append(Diagnostic("ROOM_PRECISION_GRID", Severity.INFO, f"Source-unit grid spacing: {snap_tolerance}"))
    for _, group in sorted(by_frame.items()):
        _frame_faces(group, snap_tolerance, rooms, unresolved, diagnostics)
    return RoomReconstructionResult(tuple(sorted(rooms, key=lambda r: (r.loop[0], r.area_source_units))),
                                    tuple(sorted(unresolved)), tuple(diagnostics))


def metric_area(room: RoomCandidate, scale: ScaleResolution) -> float:
    """Convert squared source units to square metres only at confirmed scale."""
    factor = scale.metres_per_unit
    if scale.state is not ScaleState.CONFIRMED or factor is None or not math.isfinite(factor) or factor <= 0:
        raise CadFailure("SCALE_NOT_CONFIRMED", "Metric area requires a confirmed positive finite scale")
    return room.area_source_units * factor ** 2
