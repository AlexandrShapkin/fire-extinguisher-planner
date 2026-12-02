"""Synthetic, source-unit oracles; no measurements derived from the parser."""
import ezdxf

from fixtures.pdf_factory import write_pdf
from fire_planner.cad.probe import SourceFormat
from fire_planner.geometry.raw_types import Confidence, Provenance, RawSegment


def segment(a, b, ref="A", *, layer=None, sheet="Model", path=()):
    return RawSegment(a, b, Provenance(SourceFormat.DXF, "a"*64, sheet, ref, layer,
                                       (), "synthetic", Confidence.EXACT, path))


def _save(doc, path, expected):
    doc.saveas(path)
    return path, expected


def rect_plan_dxf(tmp_path):
    doc = ezdxf.new()
    doc.units = 4
    doc.modelspace().add_lwpolyline([(0, 0), (6000, 0), (6000, 4000), (0, 4000)], close=True)
    return _save(doc, tmp_path / "rect.dxf", dict(area=24_000_000., bbox=(0, 0, 6000, 4000), units=4))


def bulge_polyline_dxf(tmp_path):
    doc = ezdxf.new()
    doc.modelspace().add_lwpolyline([(0, 0, 1), (1000, 0, 0)], format="xyb")
    # tan(pi/4)=1: CCW travel from the left endpoint goes below the chord.
    return _save(doc, tmp_path / "bulge.dxf", dict(bulge=1., midpoint=(500, -500)))


def arc_case_dxf(tmp_path):
    doc = ezdxf.new()
    doc.modelspace().add_arc((0, 0), 1000, 0, 90)
    return _save(doc, tmp_path / "arc.dxf", dict(start=(1000, 0), end=(0, 1000)))


def scaled_rotated_block_dxf(tmp_path):
    doc = ezdxf.new()
    doc.blocks.new("B").add_line((0, 0), (1000, 0))
    doc.modelspace().add_blockref("B", (10000, 5000), dxfattribs=dict(rotation=90, xscale=2, yscale=2))
    return _save(doc, tmp_path / "scaled.dxf", dict(start=(10000, 5000), end=(10000, 7000)))


def nested_block_dxf(tmp_path):
    doc = ezdxf.new()
    doc.blocks.new("I").add_line((0, 0), (1, 0))
    outer = doc.blocks.new("O")
    outer.add_blockref("I", (3, 0))
    outer.add_line((0, 0), (0, 2))
    doc.modelspace().add_blockref("O", (0, 0))
    return _save(doc, tmp_path / "nested.dxf", dict(paths=[("O",), ("O", "I")], omissions=[("INSERT O", 1)]))


def vector_pdf(tmp_path):
    return write_pdf(tmp_path / "vector.pdf", ("vector",)), dict(paths=2, segments=1, boundaries=1, chars=6)


def svg_plan_dxf(tmp_path):
    doc = ezdxf.new()
    block = doc.blocks.new("Preview")
    for x, y, size in [(0, 0, 20), (5, 5, 4)]:
        block.add_lwpolyline([(x, y), (x+size, y), (x+size, y+size), (x, y+size)], close=True)
    block.add_circle((10, 10), 2)
    block.add_arc((10, 10), 2, 270, 180)
    doc.modelspace().add_blockref("Preview", (0, 100))
    return _save(doc, tmp_path / "preview.dxf", {})
