import ezdxf
from fire_planner.geometry.raw_types import Transform

from fire_planner.cad.probe import SourceFormat
from fire_planner.geometry.block_flatten import flatten_inserts
from fire_planner.geometry.raw_types import RawCircle, RawPolyline, RawSegment, SourceId


def test_flatten_transform_order():
    doc = ezdxf.new()
    block = doc.blocks.new("B")
    block.add_line((0, 0), (1, 0))
    doc.modelspace().add_blockref("B", (10, 5), dxfattribs={"xscale": 2, "yscale": 2, "rotation": 90})
    result = flatten_inserts(
        doc, layout_name="Model",
        source=SourceId(SourceFormat.DXF, "2" * 64, "Model"),
    )
    line = next(p for p in result.primitives if isinstance(p, RawSegment))
    assert line.start == (10.0, 5.0)
    assert round(line.end[0], 9) == 10.0
    assert round(line.end[1], 9) == 7.0
    assert line.provenance.block_path == ("B",)


def test_axis_aligned_insert_z_does_not_change_xy():
    doc = ezdxf.new()
    doc.blocks.new("B").add_line((1, 2, 7), (3, 4))
    doc.modelspace().add_blockref("B", (5, 6, 9))
    result = flatten_inserts(doc, layout_name="Model", source=SourceId(SourceFormat.DXF, "2"*64, "Model"))
    line, = result.primitives
    assert not result.omissions and (line.start, line.end) == ((6, 8), (8, 10))


def test_near_axis_tilt_with_large_z_is_omitted():
    doc = ezdxf.new()
    block = doc.blocks.new("B")
    block.add_line((0, 0, 0), (0, 1, 0))
    block.add_line((0, 0, 1e15), (0, 1, 1e15))
    doc.modelspace().add_blockref("B", (0, 0), dxfattribs={"extrusion": (5e-13, 0, 1)})
    result = flatten_inserts(doc, layout_name="Model", source=SourceId(SourceFormat.DXF, "2"*64, "Model"))
    assert not result.primitives
    assert [(o.kind, o.count) for o in result.omissions] == [("INSERT_3D_UNSUPPORTED B", 1)]


def test_tilted_nested_insert_generating_z_is_omitted():
    doc = ezdxf.new()
    inner = doc.blocks.new("INNER")
    inner.add_line((0, 0, 0), (0, 1, 0))
    outer = doc.blocks.new("OUTER")
    outer.add_blockref("INNER", (0, 0, 0), dxfattribs={"extrusion": (1, 0, 1)})
    doc.modelspace().add_blockref("OUTER", (0, 0, 0), dxfattribs={"extrusion": (1, 0, 1)})
    result = flatten_inserts(doc, layout_name="Model", source=SourceId(SourceFormat.DXF, "2"*64, "Model"))
    # Inner (0, 1, 0) maps to (-sqrt(1/2), 0, sqrt(1/2)); applying the
    # outer OCS would yield XY (0.5, -sqrt(1/2)), not the 2D composition.
    assert not result.primitives
    assert [(o.kind, o.count) for o in result.omissions] == [("INSERT_3D_UNSUPPORTED OUTER", 1)]


def test_missing_and_overlay_blocks_are_not_expanded():
    doc = ezdxf.new()
    block = doc.blocks.new("Overlay")
    block.block.dxf.flags = 8
    block.add_line((0, 0), (1, 0))
    for name in ("Missing", "Overlay"):
        doc.modelspace().add_blockref(name, (0, 0))
    result = flatten_inserts(doc, layout_name="Model", source=SourceId(SourceFormat.DXF, "2"*64, "Model"))
    assert not result.primitives
    assert {o.kind for o in result.omissions} == {"MISSING BLOCK Missing", "XREF Overlay"}


def test_nested_mirror_replay_and_unsupported_bulges():
    doc = ezdxf.new()
    inner = doc.blocks.new("I")
    inner.add_line((0, 0), (1, 0))
    inner.add_lwpolyline([(0, 0, 1), (1, 0, 0)], format="xyb")
    outer = doc.blocks.new("O")
    outer.add_blockref("I", (2, 3))
    doc.modelspace().add_blockref("O", (5, 0), dxfattribs=dict(extrusion=(0, 0, -1)))
    doc.modelspace().add_blockref("I", (0, 0), dxfattribs=dict(yscale=2))
    result = flatten_inserts(doc, layout_name="Model", source=SourceId(SourceFormat.DXF, "2"*64, "Model"))
    line = result.primitives[0]
    assert (line.start, line.end) == ((-7, 3), (-8, 3))
    replay = Transform.identity()
    assert len(line.provenance.transform_chain) == 2
    for step in line.provenance.transform_chain:
        replay = step.compose(replay)
    assert (replay.apply((0, 0)), replay.apply((1, 0))) == (line.start, line.end)
    assert {o.kind for o in result.omissions} == {"BULGE_NONUNIFORM_SCALE", "BULGE_REFLECTION"}


def test_cycle_is_reported():
    doc = ezdxf.new()
    a = doc.blocks.new("A")
    b = doc.blocks.new("B")
    a.add_blockref("B", (0, 0))
    b.add_blockref("A", (0, 0))
    doc.modelspace().add_blockref("A", (0, 0))
    result = flatten_inserts(
        doc, layout_name="Model",
        source=SourceId(SourceFormat.DXF, "3" * 64, "Model"),
    )
    assert any(o.kind == "BLOCK CYCLE A" for o in result.omissions)


def test_nested_paths_and_depth_limit():
    doc = ezdxf.new()
    a = doc.blocks.new("A")
    b = doc.blocks.new("B")
    b.add_line((0, 0), (1, 0))
    a.add_blockref("B", (2, 0))
    doc.modelspace().add_blockref("A", (3, 0))
    result = flatten_inserts(doc, layout_name="Model", source=SourceId(SourceFormat.DXF, "4" * 64, "Model"))
    assert len(result.primitives) == 1
    assert result.primitives[0].provenance.block_path == ("A", "B")
    limited = flatten_inserts(doc, layout_name="Model", source=SourceId(SourceFormat.DXF, "4" * 64, "Model"), max_depth=1)
    assert any(o.kind == "DEPTH LIMIT B" for o in limited.omissions)


def test_circle_scale_and_unsupported_insert_cases():
    doc = ezdxf.new()
    block = doc.blocks.new("C")
    block.add_circle((0, 0), 2)
    doc.modelspace().add_blockref("C", (0, 0), dxfattribs={"xscale": 3, "yscale": 3})
    result = flatten_inserts(doc, layout_name="Model", source=SourceId(SourceFormat.DXF, "5" * 64, "Model"))
    assert next(p for p in result.primitives if isinstance(p, RawCircle)).radius == 6
    arrays = ezdxf.new()
    arr = arrays.blocks.new("A")
    arr.add_line((0, 0), (1, 0))
    arrays.modelspace().add_blockref("A", (0, 0), dxfattribs={"row_count": 2})
    array_result = flatten_inserts(arrays, layout_name="Model", source=SourceId(SourceFormat.DXF, "6" * 64, "Model"))
    assert any(o.kind == "MINSERT" for o in array_result.omissions)
