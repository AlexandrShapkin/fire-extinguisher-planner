"""Flatten DXF INSERT entities without opening external references.

The interface requires keyword-only ``source`` because registered interfaces
omit source identity.  Provenance copies its format/hash/sheet reference.
INSERT transforms are ``ocs_wcs ∘ translate(insert) ∘ rotate ∘ scale ∘
translate(-base_point)``; no geometry is approximated.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import replace
from typing import Any

from ezdxf.document import Drawing
from fire_planner.cad.diagnostics import Diagnostic, Severity
from fire_planner.cad.probe import SourceFormat
from fire_planner.geometry.dxf_primitives import _entity_parts, _validate, _ocs_transform
from fire_planner.geometry.normalize import normalize_primitives
from fire_planner.geometry.raw_types import ExtractionResult, Omission, RawArc, RawCircle, RawPolyline, SourceId, Transform


def _insert_transform(entity: Any, block: Any) -> Transform:
    base = block.block.dxf.base_point
    ins = entity.dxf.insert
    return (_ocs_transform(entity, ins.z).compose(Transform.translate(ins.x, ins.y))
            .compose(Transform.rotate(entity.dxf.rotation))
            .compose(Transform.scale(entity.dxf.xscale, entity.dxf.yscale))
            .compose(Transform.translate(-base.x, -base.y)))


def _has_z(entity: Any) -> bool:
    dxf = entity.dxf
    kind = entity.dxftype()
    if kind == "LINE":
        return bool(dxf.start.z or dxf.end.z)
    if kind in {"ARC", "CIRCLE"}:
        return bool(dxf.center.z)
    if kind in {"TEXT", "MTEXT", "INSERT"}:
        return bool(dxf.insert.z)
    if kind == "LWPOLYLINE":
        return bool(dxf.elevation)
    if kind == "POLYLINE":
        return bool(dxf.elevation.z or any(v.dxf.location.z for v in entity.vertices))
    if kind == "HATCH":
        return bool(dxf.elevation.z)
    return False


def flatten_inserts(doc: Drawing, *, layout_name: str, source: SourceId, max_depth: int = 8) -> ExtractionResult:
    """Recursively flatten inserts, preserving block paths and transform chains."""
    layout = _validate(doc, layout_name, source)
    primitives = []
    omissions: list[Omission] = []

    def branch_has_z(block, stack, depth):
        if block.block.dxf.base_point.z:
            return True
        for child in block:
            if _has_z(child):
                return True
            if child.dxftype() == "INSERT":
                name = child.dxf.name
                if name in stack or depth >= max_depth:
                    continue
                nested = doc.blocks.get(name)
                if nested is not None and not nested.block.dxf.flags & (4 | 8):
                    if branch_has_z(nested, stack + (name,), depth + 1):
                        return True
        return False

    def visit(entities: Any, path: tuple[str, ...], transform: Transform, chain: tuple[Transform, ...],
              stack: tuple[str, ...], depth: int) -> None:
        for entity in entities:
            if entity.dxftype() != "INSERT":
                for item, omission in _entity_parts(entity, source, block_path=path):
                    if omission is not None:
                        omissions.append(omission)
                    elif isinstance(item, RawPolyline) and any(item.bulges) and (transform.is_reflection or not transform.is_conformal):
                        omissions.append(Omission("BULGE_REFLECTION" if transform.is_reflection else "BULGE_NONUNIFORM_SCALE",
                                                  1, "transform does not preserve the oriented arc"))
                    elif isinstance(item, (RawArc, RawCircle)) and (not transform.is_conformal or transform.is_reflection):
                        omissions.append(Omission("ARC_REFLECTION" if isinstance(item, RawArc) else "CIRCLE_NONUNIFORM_SCALE",
                                                  1, "circular geometry transform unsupported"))
                    else:
                        mapped, = normalize_primitives((item,), transform=transform)
                        provenance = replace(item.provenance, transform_chain=item.provenance.transform_chain + chain)
                        primitives.append(replace(mapped, provenance=provenance))
                continue
            name = entity.dxf.name
            if getattr(entity.dxf, "row_count", 1) > 1 or getattr(entity.dxf, "column_count", 1) > 1:
                omissions.append(Omission("MINSERT", 1, "array insert is not expanded"))
                continue
            if name in stack:
                omissions.append(Omission(f"BLOCK CYCLE {name}", 1, "block cycle detected"))
                continue
            if depth >= max_depth:
                omissions.append(Omission(f"DEPTH LIMIT {name}", 1, "maximum INSERT nesting depth exceeded"))
                continue
            block = doc.blocks.get(name)
            if block is None:
                omissions.append(Omission(f"MISSING BLOCK {name}", 1, "block definition is missing"))
                continue
            if block.block.dxf.flags & (4 | 8):
                omissions.append(Omission(f"XREF {name}", 1, "external reference is never opened"))
                continue
            az = entity.ocs().uz
            tilted = not (abs(az.x) < 1e-12 and abs(az.y) < 1e-12)
            if tilted and (_has_z(entity) or branch_has_z(block, stack + (name,), depth + 1)):
                omissions.append(Omission(f"INSERT_3D_UNSUPPORTED {name}", 1,
                                          "tilted INSERT requires zero Z throughout its branch"))
                continue
            if az.z == 0:
                omissions.append(Omission("INSERT_EDGE_ON", 1, "edge-on block has no planar basis"))
                continue
            local = _insert_transform(entity, block)
            visit(block, path + (name,), transform.compose(local), (local,) + chain, stack + (name,), depth + 1)

    visit(layout, (), Transform.identity(), (), (), 0)
    grouped = Counter((o.kind, o.reason) for o in omissions)
    result_omissions = tuple(Omission(k, n, r) for (k, r), n in grouped.items())
    diagnostic = Diagnostic("BLOCK_FLATTEN_COMPLETE", Severity.INFO,
                            f"Flattened {len(primitives)} primitives and {sum(o.count for o in result_omissions)} omissions")
    return ExtractionResult(tuple(primitives), result_omissions, (diagnostic,))
