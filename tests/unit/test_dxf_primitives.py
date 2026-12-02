import ezdxf

from fire_planner.cad.probe import SourceFormat
from fire_planner.geometry.dxf_primitives import extract_dxf_primitives
from fire_planner.geometry.raw_types import RawArc, RawBoundaryLoop, RawCircle, RawPolyline, RawSegment, RawTextAnchor, SourceId


def source():
    return SourceId(SourceFormat.DXF, "1" * 64, "Model")


def test_elevation_mirror_and_3d_omissions():
    doc = ezdxf.new()
    m = doc.modelspace()
    for normal in [(0, 0, 1), (0, 0, -1), (0, .6, .8)]:
        m.add_lwpolyline([(1, 2), (3, 4)], dxfattribs=dict(extrusion=normal, elevation=100))
    m.add_lwpolyline([(1, 2, 1), (3, 4, 0)], format="xyb", dxfattribs=dict(extrusion=(0, 0, -1)))
    m.add_polyline3d([(0, 0, 0), (1, 2, 3)], dxfattribs=dict(extrusion=(1, 0, 0)))
    result = extract_dxf_primitives(doc, layout_name="Model", source=source())
    by_ref = {p.provenance.entity_ref: p for p in result.primitives}
    straight, mirrored, tilted = [by_ref[m[i].dxf.handle] for i in range(3)]
    assert straight.points == ((1, 2), (3, 4)) and mirrored.points == ((-1, 2), (-3, 4))
    assert tilted.points == tuple((p.x, p.y) for p in m[2].vertices_in_wcs())
    assert {o.kind for o in result.omissions} == {"BULGE_MIRRORED_OCS", "POLYLINE_3D"}


def test_hatch_paths_omit_only_unsupported_siblings():
    doc = ezdxf.new()
    paths = doc.modelspace().add_hatch().paths
    paths.add_polyline_path([(0, 0), (3, 0), (0, 3)], is_closed=False)
    paths.add_polyline_path([(0, 0, 1), (3, 0), (0, 3)], is_closed=True)
    paths.add_edge_path().add_arc((0, 0), 2, 0, 90)
    straight = paths.add_edge_path(flags=1)
    for a, b in [((0, 0), (3, 0)), ((3, 0), (0, 3)), ((0, 3), (0, 0))]:
        straight.add_line(a, b)
    result = extract_dxf_primitives(doc, layout_name="Model", source=source())
    loop, = result.primitives
    assert loop.points == ((0, 0), (3, 0), (0, 3), (0, 0)) and loop.is_outer
    assert {o.kind: o.count for o in result.omissions} == {"HATCH_PATH_UNSUPPORTED": 2, "HATCH_EDGE_CURVE": 1}


def test_extract_line_and_lwpolyline():
    doc = ezdxf.new()
    model = doc.modelspace()
    model.add_line((1, 2), (3, 4))
    model.add_lwpolyline([(0, 0, 0, 0, 0.25), (2, 0, 0, 0, 0)], format="xyseb", close=True)
    result = extract_dxf_primitives(doc, layout_name="Model", source=source())
    assert len(result.primitives) == 2
    line = next(p for p in result.primitives if isinstance(p, RawSegment))
    poly = next(p for p in result.primitives if isinstance(p, RawPolyline))
    assert line.start == (1.0, 2.0)
    assert poly.points == ((0.0, 0.0), (2.0, 0.0))
    assert poly.bulges == (0.25, 0.0)


def test_insert_is_an_omission_and_drawing_is_unchanged():
    doc = ezdxf.new()
    model = doc.modelspace()
    block = doc.blocks.new("B")
    block.add_line((0, 0), (1, 0))
    model.add_blockref("B", (5, 5))
    before = len(model)
    result = extract_dxf_primitives(doc, layout_name="Model", source=source())
    assert len(model) == before
    assert any(o.kind == "INSERT B" for o in result.omissions)


def test_all_supported_entity_counts_and_repeatability():
    doc = ezdxf.new()
    model = doc.modelspace()
    model.add_line((0, 0), (1, 0))
    model.add_lwpolyline([(0, 0, 0, 0, 0.5), (1, 0, 0, 0, 0)], format="xyseb")
    model.add_circle((2, 2), 1)
    model.add_arc((4, 4), 1, 0, 90)
    hatch = model.add_hatch()
    hatch.paths.add_polyline_path([(0, 0), (1, 0), (1, 1)], is_closed=True)
    model.add_text("label", dxfattribs={"insert": (3, 3), "height": 2})
    before = len(model)
    result = extract_dxf_primitives(doc, layout_name="Model", source=source())
    assert len(model) == before
    assert sum(isinstance(p, RawSegment) for p in result.primitives) == 1
    assert sum(isinstance(p, RawPolyline) for p in result.primitives) == 1
    assert sum(isinstance(p, RawCircle) for p in result.primitives) == 1
    assert sum(isinstance(p, RawArc) for p in result.primitives) == 1
    assert sum(isinstance(p, RawBoundaryLoop) for p in result.primitives) == 1
    assert sum(isinstance(p, RawTextAnchor) for p in result.primitives) == 1
    assert result == extract_dxf_primitives(doc, layout_name="Model", source=source())
