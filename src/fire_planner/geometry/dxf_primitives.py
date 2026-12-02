"""DXF primitive extraction.

The registered interface historically omitted source identity; this module
therefore requires keyword-only ``source``.  Its format, hash, and sheet
reference are copied into every primitive provenance.  OCS-to-WCS conversion
is explicit and a hatch remains a boundary (never a line).
"""
from __future__ import annotations

from collections import Counter
from math import dist
from ezdxf.entities.boundary_paths import PolylinePath, LineEdge
from typing import Any

from ezdxf.document import Drawing
from ezdxf.math import Vec3

from fire_planner.cad.diagnostics import Diagnostic, Severity
from fire_planner.cad.probe import SourceFormat
from fire_planner.geometry.raw_types import (
    Confidence, ExtractionResult, Omission, Point, Provenance, RawArc,
    RawBoundaryLoop, RawCircle, RawPolyline, RawPrimitive, RawSegment,
    RawTextAnchor, SourceId, Transform,
)
from fire_planner.cad.diagnostics import CadFailure


def _validate(doc: Drawing, layout_name: str, source: SourceId) -> Any:
    if source.format is not SourceFormat.DXF:
        raise CadFailure("DXF_SOURCE_INVALID", "source.format must be SourceFormat.DXF")
    if not source.sheet_ref:
        raise CadFailure("DXF_SOURCE_INVALID", "source.sheet_ref must be non-empty")
    try:
        return doc.layouts.get(layout_name)
    except Exception as exc:
        raise CadFailure("DXF_LAYOUT_NOT_FOUND", f"layout does not exist: {layout_name}") from exc


def _default_extrusion(entity: Any) -> bool:
    value = getattr(entity.dxf, "extrusion", Vec3(0, 0, 1))
    return tuple(round(float(x), 12) for x in value) == (0.0, 0.0, 1.0)


def _ocs_transform(entity: Any, elevation: float = 0) -> Transform:
    ocs = entity.ocs()
    origin = ocs.to_wcs(Vec3(0, 0, elevation))
    x = ocs.to_wcs(Vec3(1, 0, 0))
    y = ocs.to_wcs(Vec3(0, 1, 0))
    return Transform(x.x, y.x, x.y, y.y, origin.x, origin.y)


def _wcs(entity: Any, point: Any) -> Point:
    p = entity.ocs().to_wcs(Vec3(*point)) if not _default_extrusion(entity) else Vec3(*point)
    return (float(p.x), float(p.y))


def _prov(source: SourceId, entity: Any, method: str, confidence: Confidence,
          chain: tuple[Transform, ...] = (), block_path: tuple[str, ...] = ()) -> Provenance:
    return Provenance(source.format, source.sha256, source.sheet_ref,
                      str(getattr(entity.dxf, "handle", "")) or None,
                      getattr(entity.dxf, "layer", None), chain, method,
                      confidence, block_path)


def _map_entity(entity: Any, source: SourceId, *,
                block_path: tuple[str, ...] = (),
                transform_chain: tuple[Transform, ...] = ()) -> tuple[RawPrimitive | None, Omission | None]:
    kind = entity.dxftype()
    dxf = entity.dxf
    chain = transform_chain
    if kind == "POLYLINE" and (entity.is_3d_polyline or entity.is_polygon_mesh or entity.is_poly_face_mesh):
        return None, Omission("POLYLINE_3D", 1, "3D polyline is not a 2D plan primitive")
    if kind in {"LWPOLYLINE", "POLYLINE"}:
        elevation = dxf.elevation if kind == "LWPOLYLINE" else dxf.elevation.z
        if dxf.extrusion.z == 0:
            return None, Omission("POLYLINE_EDGE_ON", 1, "edge-on OCS has no planar basis")
        basis = _ocs_transform(entity, elevation)
        if not basis.is_identity:
            chain = (basis,) + chain
    p = _prov(source, entity, f"dxf:{kind}", Confidence.EXACT, chain, block_path)
    if kind == "LINE":
        return RawSegment((dxf.start.x, dxf.start.y), (dxf.end.x, dxf.end.y), p), None
    if kind in {"LWPOLYLINE", "POLYLINE"}:
        values = (entity.get_points("xyb") if kind == "LWPOLYLINE" else
                  [(v.dxf.location.x, v.dxf.location.y, v.dxf.bulge) for v in entity.vertices])
        bulges = tuple(float(v[2]) for v in values)
        if any(bulges) and (basis.is_reflection or not basis.is_conformal):
            return None, Omission("BULGE_MIRRORED_OCS" if basis.is_reflection else "BULGE_NONUNIFORM_OCS",
                                  1, "projected OCS does not preserve the oriented arc")
        return RawPolyline(tuple(_wcs(entity, (x, y, elevation)) for x, y, _ in values),
                           bool(entity.closed if kind == "LWPOLYLINE" else entity.is_closed), p, bulges), None
    if kind in {"ARC", "CIRCLE"}:
        if not _default_extrusion(entity):
            return None, Omission(f"{kind}_OCS", 1, "non-default extrusion is not converted for this primitive")
        center = (dxf.center.x, dxf.center.y)
        if kind == "ARC":
            return RawArc(center, dxf.radius, dxf.start_angle, dxf.end_angle, p), None
        return RawCircle(center, dxf.radius, p), None
    if kind in {"TEXT", "MTEXT"}:
        insert = dxf.insert
        height = abs(float(dxf.height if kind == "TEXT" else dxf.char_height))
        text = dxf.text if kind == "TEXT" else entity.text
        tp = _prov(source, entity, "dxf:TEXT(derived-bbox)", Confidence.DERIVED, chain, block_path)
        return RawTextAnchor((insert.x, insert.y, insert.x, insert.y + height), text, tp), None
    if kind == "INSERT":
        return None, Omission(f"INSERT {dxf.name}", 1, "block content requires flatten_inserts (RAW-01-005)")
    reason = f"{kind} is not converted at this stage"
    return None, Omission(kind, 1, reason)


def _entity_parts(entity, source, *, block_path=()):
    if entity.dxftype() != "HATCH":
        yield _map_entity(entity, source, block_path=block_path)
        return
    if entity.dxf.extrusion.z == 0:
        yield None, Omission("HATCH_PATH_UNSUPPORTED", len(entity.paths), "edge-on hatch")
        return
    basis = _ocs_transform(entity, entity.dxf.elevation.z)
    prov = _prov(source, entity, "dxf:HATCH", Confidence.EXACT,
                 () if basis.is_identity else (basis,), block_path)
    for i, path in enumerate(entity.paths):
        points = []
        if isinstance(path, PolylinePath):
            if path.is_closed and not any(v[2] for v in path.vertices):
                points = [v[:2] for v in path.vertices]
        elif any(not isinstance(edge, LineEdge) for edge in path.edges):
            yield None, Omission("HATCH_EDGE_CURVE", 1, "curved hatch boundary is not flattened")
            continue
        elif path.edges and all(dist(edge.end, path.edges[(j+1) % len(path.edges)].start) <= 1e-9
                                for j, edge in enumerate(path.edges)):
            points = [tuple(edge.start) for edge in path.edges]
        if len(set(points)) < 3:
            yield None, Omission("HATCH_PATH_UNSUPPORTED", 1, "expected a closed straight boundary")
            continue
        if points[0] != points[-1]:
            points.append(points[0])
        flags = getattr(path, "path_type_flags", None)
        yield RawBoundaryLoop(tuple(map(basis.apply, points)), i == 0 if flags is None else bool(flags & 1), prov), None


def _extract_entities(entities: Any, source: SourceId) -> tuple[list[RawPrimitive], list[Omission]]:
    primitives: list[RawPrimitive] = []
    omissions: list[Omission] = []
    for entity in entities:
        for primitive, omission in _entity_parts(entity, source):
            if primitive is not None:
                primitives.append(primitive)
            if omission is not None:
                omissions.append(omission)
    counts: Counter[tuple[str, str]] = Counter((o.kind, o.reason) for o in omissions)
    return primitives, [Omission(k, n, r) for (k, r), n in counts.items()]


def extract_dxf_primitives(doc: Drawing, *, layout_name: str, source: SourceId) -> ExtractionResult:
    """Extract only top-level entities from *layout_name*; the drawing is untouched."""
    layout = _validate(doc, layout_name, source)
    primitives, omissions = _extract_entities(layout, source)
    diagnostic = Diagnostic("DXF_EXTRACTION_COMPLETE", Severity.INFO,
                            f"Extracted {len(primitives)} primitives and {sum(o.count for o in omissions)} omissions")
    return ExtractionResult(tuple(primitives), tuple(omissions), (diagnostic,))
