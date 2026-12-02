"""Local proposed-geometry command.

This is proposed geometry in source units, not a metric or normative result;
doors never close openings; unresolved boundaries are reported, not repaired.
No scale is applied and these values are not metres.
"""
from __future__ import annotations

import html
import json
import math
import os
import sys
from tempfile import NamedTemporaryFile
from collections import Counter
from pathlib import Path

import pdfplumber
from pdfminer.psexceptions import PSException
from pdfplumber.utils.exceptions import MalformedPDFException, PdfminerException

from fire_planner.cad.diagnostics import CadFailure, Diagnostic, Severity
from fire_planner.cad.dxf_reader import read_dxf
from fire_planner.cad.fingerprint import SourceFingerprint
from fire_planner.cad.probe import SourceFormat, probe
from fire_planner.geometry.block_flatten import flatten_inserts
from fire_planner.geometry.doors import door_candidates
from fire_planner.geometry.dxf_primitives import extract_dxf_primitives
from fire_planner.geometry.pdf_primitives import extract_pdf_primitives
from fire_planner.geometry.raw_types import (
    RawArc, RawBoundaryLoop, RawCircle, RawFlattenedCurve, RawImageRef,
    RawPolyline, RawSegment, RawTextAnchor, ReviewState, SourceId, bounding_box, primitive_kind,
)
from fire_planner.geometry.rooms import reconstruct_rooms
from fire_planner.geometry.walls import wall_candidates
from fire_planner.geometry.door_semantics import classify_door_candidates
from fire_planner.geometry.plan_selection import PlanRegion
from fire_planner.geometry.region_scope import scope_primitives
from fire_planner.geometry.semantics import SymbolThreshold, classify_primitives


def _fp(value: SourceFingerprint) -> dict[str, object]:
    return {"sha256": value.sha256, "size_bytes": value.size_bytes}


def _diag(value: Diagnostic) -> dict[str, object]:
    return {"code": value.code, "severity": value.severity.value, "message": value.message,
            "entity_refs": list(value.entity_refs)}


def _num(value: float) -> str:
    return f"{value:.6g}"


def _points(points) -> str:
    return " ".join(f"{_num(x)},{_num(y)}" for x, y in points)


def _polyline_spans(p):
    for i in range(len(p.points) if p.closed else len(p.points) - 1):
        yield p.points[i], p.points[(i + 1) % len(p.points)], p.bulges[i] if p.bulges else 0


def _polyline_path(p):
    commands = [f"M {_points(p.points[:1])}"]
    for start, end, bulge in _polyline_spans(p):
        target = _points([end])
        if bulge:
            theta = 4 * math.atan(bulge)
            radius = _num(math.dist(start, end) * (1 + bulge * bulge) / (4 * abs(bulge)))
            commands.append(f"A {radius} {radius} 0 {int(abs(theta) > math.pi)} {int(theta > 0)} {target}")
        else:
            commands.append(f"L {target}")
    if p.closed:
        commands.append("Z")
    return " ".join(commands)


def render_svg(*, primitives, walls, doors, rooms, unresolved_loops, title: str) -> str:
    """Render a deterministic, self-contained source-unit preview."""
    boxes = [bounding_box(p) for p in primitives]
    # Vertex-only bounds clip the arc. Enlarge by the sagitta (a conservative
    # bound on the arc's excursion outside the chord's bounding box).
    for p in primitives:
        if isinstance(p, RawPolyline):
            for a, b, bulge in _polyline_spans(p):
                if bulge:
                    s = math.dist(a, b) * abs(bulge) / 2
                    boxes.append((min(a[0], b[0])-s, min(a[1], b[1])-s,
                                  max(a[0], b[0])+s, max(a[1], b[1])+s))
    boxes += [(min(x for x, _ in r.loop), min(y for _, y in r.loop),
               max(x for x, _ in r.loop), max(y for _, y in r.loop)) for r in rooms]
    if not boxes:
        boxes = [(0., 0., 1., 1.)]
    x0, y0 = min(b[0] for b in boxes), min(b[1] for b in boxes)
    x1, y1 = max(b[2] for b in boxes), max(b[3] for b in boxes)
    pad = max(x1 - x0, y1 - y0, 1.) * .05
    x0, y0, x1, y1 = x0 - pad, y0 - pad, x1 + pad, y1 + pad
    width, height = x1 - x0, y1 - y0
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{_num(width)}" height="{_num(height)}" viewBox="{_num(x0)} {_num(y0)} {_num(width)} {_num(height)}">',
           f"<title>{html.escape(title)}</title>",
           f'<g transform="translate(0,{_num(y0 + y1)}) scale(1,-1)">']
    out.append('<g id="primitives" class="primitive" fill="none" stroke="#888" stroke-width="0.5">')
    for p in primitives:
        if isinstance(p, RawSegment):
            out.append(f'<line x1="{_num(p.start[0])}" y1="{_num(p.start[1])}" x2="{_num(p.end[0])}" y2="{_num(p.end[1])}"/>')
        elif isinstance(p, RawPolyline):
            out.append(f'<path d="{_polyline_path(p)}"/>')
        elif isinstance(p, (RawFlattenedCurve, RawBoundaryLoop)):
            out.append(f'<polyline points="{_points(p.points)}"/>')
        elif isinstance(p, RawCircle):
            out.append(f'<circle cx="{_num(p.center[0])}" cy="{_num(p.center[1])}" r="{_num(p.radius)}"/>')
        elif isinstance(p, RawArc):
            start, end = p.start_angle_deg, p.end_angle_deg
            if end < start:
                end += 360
            def point(angle):
                theta = math.radians(angle)
                return (p.center[0] + p.radius * math.cos(theta), p.center[1] + p.radius * math.sin(theta))
            radius = _num(p.radius)
            out.append(f'<path d="M {_points([point(start)])} A {radius} {radius} 0 {int(end-start > 180)} 1 {_points([point(end)])}"/>')
        # Text and images have no safe geometric representation in this preview.
    out.append("</g>")
    out.append('<g id="walls" class="wall" fill="none" stroke="#06c" stroke-width="2">')
    for w in walls:
        out.append(f'<line x1="{_num(w.segment.start[0])}" y1="{_num(w.segment.start[1])}" x2="{_num(w.segment.end[0])}" y2="{_num(w.segment.end[1])}"/>')
    out.append("</g>")
    out.append('<g id="doors" class="door" fill="none" stroke="#d22" stroke-width="2" stroke-dasharray="4,3">')
    for d in doors:
        out.append(f'<line x1="{_num(d.gap_start[0])}" y1="{_num(d.gap_start[1])}" x2="{_num(d.gap_end[0])}" y2="{_num(d.gap_end[1])}"/>')
    out.append("</g>")
    out.append('<g id="rooms" class="room" fill="#2a4" fill-opacity="0.2" fill-rule="evenodd">')
    for r in rooms:
        paths = " ".join(f"M {_points(ring)} Z" for ring in (r.loop, *r.holes))
        out.append(f'<path d="{paths}" fill-rule="evenodd"/>')
    out.append("</g>")
    out.append('<g id="unresolved" class="unresolved" fill="none" stroke="#e80" stroke-width="2" stroke-dasharray="5,3">')
    for loop in unresolved_loops:
        out.append(f'<polyline points="{_points(loop)}"/>')
    out.extend(["</g>", "</g>", "</svg>"])
    return "\n".join(out) + "\n"


def run_geometry(path: Path, *, layout=None, page=None, region=None, output_dir=None,
                 svg=None, min_length=0.0, max_gap=0.0, angle_tolerance=2.0,
                 min_door_width=0.6, max_door_width=1.5, snap_tolerance=0.0,
                  max_primitives=500, semantic_filter=False, min_symbol_size=None,
                  symbol_fraction=0.01) -> int:
    """Produce proposed source-unit geometry, never a metric or normative result."""
    try:
        source = probe(path)
        if source.format is SourceFormat.UNKNOWN or source.format is SourceFormat.DWG:
            raise CadFailure("SOURCE_FORMAT_UNSUPPORTED", "Geometry requires DXF or PDF")
        if page is None:
            page = 1
        source_id = SourceId(source.format, source.fingerprint.sha256,
                             f"page:{page}" if source.format is SourceFormat.PDF else (layout or "Model"))
        if source.format is SourceFormat.DXF:
            doc = read_dxf(path)
            inventory = extract_dxf_primitives(doc, layout_name=layout or "Model", source=source_id)
            # Extraction intentionally keeps INSERT as an omission; flattening resolves its geometry.
            geometric = flatten_inserts(doc, layout_name=layout or "Model", source=source_id)
            sheet = layout or "Model"
        else:
            if page < 1:
                raise CadFailure("PDF_PAGE_INVALID", "page must be positive")
            parser_errors = (PSException, MalformedPDFException, PdfminerException, OSError, ValueError, IndexError, KeyError)
            try:
                pdf = pdfplumber.open(path)
            except parser_errors as exc:
                raise CadFailure("PDF_OPEN_FAILED", "Cannot open PDF document") from exc
            try:
                with pdf:
                    if page > len(pdf.pages):
                        raise CadFailure("PDF_PAGE_INVALID", "page is outside the document")
                    pdf_page = pdf.pages[page - 1]
                    box = region or (0., 0., float(pdf_page.width), float(pdf_page.height))
                    inventory = extract_pdf_primitives(pdf_page, region_bbox=box, source=source_id)
            except parser_errors as exc:
                raise CadFailure("PDF_PAGE_INVALID", "Cannot interpret PDF page") from exc
            geometric = inventory
            sheet = f"page:{page}"
        working = geometric.primitives
        scope = None
        classified = None
        if semantic_filter or region is not None or min_symbol_size is not None:
            if region is not None:
                if len(region) != 4:
                    raise CadFailure("SCOPE_INVALID_REGION", "region must be X0,Y0,X1,Y1")
                scope = scope_primitives(
                    working,
                    regions=(PlanRegion("cli", tuple(region), "layout", (), None,
                                        ReviewState.PROPOSED),),
                )
                working = scope.in_scope
            if semantic_filter and min_symbol_size is None:
                all_boxes = [bounding_box(p) for p in geometric.primitives]
                diagonal = math.dist(
                    (min(box[0] for box in all_boxes), min(box[1] for box in all_boxes)),
                    (max(box[2] for box in all_boxes), max(box[3] for box in all_boxes)),
                ) if all_boxes else None
                threshold = SymbolThreshold("relative", symbol_fraction)
                classified = classify_primitives(
                    working, threshold=threshold, reference_diagonal=diagonal)
                cutoff = threshold.value * diagonal if diagonal is not None else None
            else:
                threshold = SymbolThreshold("absolute", 500.0 if min_symbol_size is None else min_symbol_size)
                classified = classify_primitives(working, threshold=threshold)
                cutoff = threshold.value
            working = classified.structural + classified.fills
        walls = wall_candidates(working, min_length=min_length, max_gap=max_gap,
                                angle_tolerance_deg=angle_tolerance)
        doors = door_candidates(walls, working, min_width=min_door_width,
                                max_width=max_door_width)
        door_evidence = classify_door_candidates(doors, working) if classified is not None else ()
        reconstruction = reconstruct_rooms(walls, doors, snap_tolerance=snap_tolerance)
        diagnostics_by_key = {}
        initial = inventory.diagnostics if inventory is not geometric else ()
        for d in (*initial, *geometric.diagnostics, *reconstruction.diagnostics):
            diagnostics_by_key.setdefault((d.code, d.message), _diag(d))
        diagnostics = list(diagnostics_by_key.values())
        items = geometric.primitives[:max_primitives]
        kinds = Counter(primitive_kind(p) for p in geometric.primitives)
        result = {
            "command": "geometry", "format": source.format.value, "sheet": sheet,
            "fingerprint": _fp(source.fingerprint),
            "status": "partial_geometry" if reconstruction.unresolved_loops or any(d["severity"] in {"WARNING", "BLOCKING"} for d in diagnostics) else "proposed_geometry",
            "scale_confirmed": False,
            "primitives": {"count": len(geometric.primitives), "truncated": len(geometric.primitives) > max_primitives,
                           "items": [p.to_dict() for p in items], "kinds": dict(sorted(kinds.items()))},
            "omissions": [o.to_dict() for o in geometric.omissions],
            "walls": [{"start": list(w.segment.start), "end": list(w.segment.end), "kind": w.kind,
                       "evidence": list(w.evidence), "review_state": w.review_state.value} for w in walls],
            "doors": (
                [{"gap_start": list(item.gap.gap_start), "gap_end": list(item.gap.gap_end),
                  "width": item.gap.width, "kind": item.kind.value,
                  "evidence": list(item.evidence), "review_state": item.review_state.value}
                 for item in door_evidence]
                if classified is not None else
                [{"gap_start": list(d.gap_start), "gap_end": list(d.gap_end), "width": d.width,
                  "evidence": list(d.evidence), "review_state": d.review_state.value} for d in doors]
            ),
            "rooms": [r.to_dict() for r in reconstruction.rooms],
            "unresolved_loops": [[list(p) for p in loop] for loop in reconstruction.unresolved_loops],
            "diagnostics": diagnostics,
        }
        if classified is not None:
            result["semantic"] = classified.to_dict()
            result["semantic"]["symbol_threshold"] = {
                "mode": threshold.mode, "value": threshold.value, "cutoff": cutoff,
            }
            result["diagnostics"].extend(_diag(d) for d in classified.diagnostics)
            result["out_of_scope"] = {"count": len(scope.out_of_scope) if scope else 0,
                                      "omissions": [o.to_dict() for o in scope.omissions] if scope else []}
        if source.format is SourceFormat.DXF:
            result["extraction"] = {"primitive_count": len(inventory.primitives),
                                    "omission_count": sum(o.count for o in inventory.omissions)}
        if probe(path).fingerprint != source.fingerprint:
            raise CadFailure("SOURCE_CHANGED", "Source changed during geometry extraction")
        if svg is not None:
            try:
                svg_path = Path(svg)
                if (svg_path.resolve() == path.resolve() or
                        (svg_path.exists() and os.path.samestat(os.stat(svg_path), os.stat(path)))):
                    raise CadFailure("SVG_DESTINATION_IS_SOURCE", "refusing to overwrite the source with the preview")
                preview = render_svg(primitives=geometric.primitives, walls=walls, doors=doors,
                                     rooms=reconstruction.rooms, unresolved_loops=reconstruction.unresolved_loops,
                                     title="geometry preview")
                svg_path.parent.mkdir(parents=True, exist_ok=True)
                # Replace a directory entry, never truncate an existing inode.
                with NamedTemporaryFile(dir=svg_path.parent, mode="w", encoding="utf-8", delete_on_close=False) as tmp:
                    tmp.write(preview)
                    tmp.close()
                    os.replace(tmp.name, svg_path)
            except OSError as exc:
                raise CadFailure("SVG_WRITE_FAILED", "Cannot write SVG preview") from exc
        elif output_dir is not None:
            pass
        print(json.dumps(result, sort_keys=True, allow_nan=False, ensure_ascii=False))
        return 2 if result["status"] == "partial_geometry" else 0
    except CadFailure as failure:
        print(json.dumps({"code": failure.code, "message": failure.message},
                         sort_keys=True, ensure_ascii=False), file=sys.stderr)
        return 1
