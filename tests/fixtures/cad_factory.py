from pathlib import Path

import ezdxf


def write_rect_plan(path: Path, *, insunits: int, units_per_m: float) -> Path:
    """Generate a synthetic 6 x 4 m rectangle, block and annotation."""
    doc = ezdxf.new("R2018")
    doc.header["$INSUNITS"] = insunits
    doc.layers.new("ARCH-17")
    model = doc.modelspace()
    u = units_per_m
    model.add_lwpolyline(
        [(0, 0), (6*u, 0), (6*u, 4*u), (0, 4*u)],
        close=True, dxfattribs={"layer": "ARCH-17"},
    )
    block = doc.blocks.new("SYNTH_DOOR")
    block.add_line((0, 0), (0, 0.9*u))
    model.add_blockref("SYNTH_DOOR", (2*u, 0))
    model.add_text("R01", dxfattribs={"insert": (3*u, 2*u), "height": 0.2*u})
    doc.layouts.new("Empty sheet")
    doc.saveas(path)
    return path
