import hashlib
import math

import pdfplumber
from ezdxf.math import bulge_to_arc

from fixtures import geometry_factory as cases
from fire_planner.cad.dxf_reader import read_dxf
from fire_planner.cad.probe import SourceFormat
from fire_planner.geometry.block_flatten import flatten_inserts
from fire_planner.geometry.dxf_primitives import extract_dxf_primitives
from fire_planner.geometry.pdf_primitives import extract_pdf_primitives
from fire_planner.geometry.raw_types import (
    RawBoundaryLoop, RawSegment, RawTextAnchor, SourceId, Transform, bounding_box,
)


def _source(path, fmt, sheet):
    return SourceId(fmt, hashlib.sha256(path.read_bytes()).hexdigest(), sheet)


def _dxf(case, tmp_path):
    path, expected = case(tmp_path)
    return read_dxf(path), dict(layout_name="Model", source=_source(path, SourceFormat.DXF, "Model")), expected


def _close(values, oracle):
    assert all(math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-12) for a, b in zip(values, oracle, strict=True))


def test_rectangle(tmp_path):
    doc, args, expected = _dxf(cases.rect_plan_dxf, tmp_path)
    poly, = extract_dxf_primitives(doc, **args).primitives
    assert doc.units == expected["units"] and poly.closed
    _close(bounding_box(poly), expected["bbox"])
    points = poly.points
    twice_area = sum(x*v-y*u for (x,y),(u,v) in zip(points, points[1:] + points[:1]))
    _close([abs(twice_area)/2], [expected["area"]])
    # A wrong transform must fail the analytic width check.
    xs = [Transform.scale(2, 1).apply(p)[0] for p in points]
    assert not math.isclose(max(xs)-min(xs), expected["bbox"][2]-expected["bbox"][0], rel_tol=1e-9)


def test_bulge(tmp_path):
    doc, args, expected = _dxf(cases.bulge_polyline_dxf, tmp_path)
    poly, = extract_dxf_primitives(doc, **args).primitives
    bulge = poly.bulges[0]
    assert bulge == expected["bulge"]
    center, start, _, radius = bulge_to_arc(*poly.points, bulge)
    halfway = start + 2 * math.atan(bulge)
    _close((center.x + radius*math.cos(halfway), center.y + radius*math.sin(halfway)), expected["midpoint"])


def test_geo_ex_01_confirmed_area(tmp_path):
    from fire_planner.cad.scale_types import ScaleResolution, ScaleState
    from fire_planner.geometry.rooms import metric_area, reconstruct_rooms
    from fire_planner.geometry.walls import wall_candidates

    doc, args, expected = _dxf(cases.rect_plan_dxf, tmp_path)
    walls = wall_candidates(flatten_inserts(doc, **args).primitives, min_length=0, max_gap=0, angle_tolerance_deg=1)
    room, = reconstruct_rooms(walls, (), snap_tolerance=0).rooms
    assert room.area_source_units == expected["area"] == 24_000_000
    assert metric_area(room, ScaleResolution(ScaleState.CONFIRMED, .001, (), ())) == 24.


def test_arc(tmp_path):
    doc, args, expected = _dxf(cases.arc_case_dxf, tmp_path)
    arc, = extract_dxf_primitives(doc, **args).primitives
    for angle, key in [(arc.start_angle_deg, "start"), (arc.end_angle_deg, "end")]:
        theta = math.radians(angle)
        _close((arc.center[0]+arc.radius*math.cos(theta), arc.center[1]+arc.radius*math.sin(theta)), expected[key])


def test_block_transform(tmp_path):
    doc, args, expected = _dxf(cases.scaled_rotated_block_dxf, tmp_path)
    line, = flatten_inserts(doc, **args).primitives
    _close(line.start, expected["start"])
    _close(line.end, expected["end"])


def test_nested(tmp_path):
    doc, args, expected = _dxf(cases.nested_block_dxf, tmp_path)
    raw = extract_dxf_primitives(doc, **args)
    assert [(o.kind, o.count) for o in raw.omissions] == expected["omissions"]
    lines = flatten_inserts(doc, **args).primitives
    assert all(isinstance(p, RawSegment) for p in lines)
    assert sorted(p.provenance.block_path for p in lines) == expected["paths"]


def test_vector_pdf(tmp_path):
    path, expected = cases.vector_pdf(tmp_path)
    with pdfplumber.open(path) as pdf:
        page = pdf.pages[0]
        result = extract_pdf_primitives(page, region_bbox=page.bbox, source=_source(path, SourceFormat.PDF, "page:1"))
    segments = sum(isinstance(p, RawSegment) for p in result.primitives)
    loops = sum(isinstance(p, RawBoundaryLoop) for p in result.primitives)
    assert (segments, loops, segments+loops) == (expected["segments"], expected["boundaries"], expected["paths"])
    assert sum(len(p.text) for p in result.primitives if isinstance(p, RawTextAnchor)) == expected["chars"]
