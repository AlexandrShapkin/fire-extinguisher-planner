from pathlib import Path

import ezdxf
from fire_planner.local.preview import build_preview


def test_packaged_demo_dxf_is_importable_and_has_documented_dimensions() -> None:
    path = Path(__file__).parents[1] / "packaging" / "windows" / "demo" / "demo-building.dxf"
    document = ezdxf.readfile(path)
    extents = []
    for entity in document.modelspace():
        if entity.dxftype() == "LINE":
            extents.extend(
                [
                    (entity.dxf.start.x, entity.dxf.start.y),
                    (entity.dxf.end.x, entity.dxf.end.y),
                ]
            )
    assert len(extents) == 8
    assert max(point[0] for point in extents) == 6
    assert max(point[1] for point in extents) == 4


def test_packaged_demo_dxf_builds_local_preview() -> None:
    path = Path(__file__).parents[1] / "packaging" / "windows" / "demo" / "demo-building.dxf"
    preview = build_preview(path.read_bytes(), path.name, 1, None)
    assert preview["format"] == "dxf"
    assert preview["source_frame"] == "dxf-modelspace-native"
    assert preview["width"] == 6
    assert preview["height"] == 4
    assert preview["truncated"] is False
