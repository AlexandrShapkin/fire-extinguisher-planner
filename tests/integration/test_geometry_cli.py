import json
import os
import pytest
from html.parser import HTMLParser
import subprocess
import sys

from fixtures.geometry_factory import bulge_polyline_dxf, rect_plan_dxf, svg_plan_dxf
from fixtures.pdf_factory import write_pdf


class _SvgParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.elements = []
        self._groups = []

    def _start(self, tag, attrs):
        attributes = dict(attrs)
        self.elements.append((tag, attributes, tuple(self._groups)))
        if tag == "g":
            self._groups.append(attributes.get("id"))

    def handle_starttag(self, tag, attrs):
        self._start(tag, attrs)

    def handle_startendtag(self, tag, attrs):
        self._start(tag, attrs)
        if tag == "g":
            self._groups.pop()

    def handle_endtag(self, tag):
        if tag == "g":
            self._groups.pop()


def test_geometry_dxf_json_and_svg(tmp_path):
    path, _ = svg_plan_dxf(tmp_path)
    original = path.read_bytes()
    svg = tmp_path / "preview.svg"
    completed = subprocess.run(
        [sys.executable, "-m", "fire_planner", "geometry", str(path), "--svg", str(svg)],
        check=False, capture_output=True,
    )
    assert completed.returncode == 0
    result = json.loads(completed.stdout)
    assert result["command"] == "geometry"
    assert result["scale_confirmed"] is False
    assert result["primitives"]["count"] == 4
    assert result["extraction"] == {"primitive_count": 0, "omission_count": 1}
    parser = _SvgParser()
    parser.feed(svg.read_text(encoding="utf-8"))
    assert {attrs.get("id") for _, attrs, _ in parser.elements} >= {
        "primitives", "walls", "doors", "rooms", "unresolved",
    }
    rooms = [element for element in parser.elements if element[2][-1:] == ("rooms",)]
    assert sum(tag == "path" for tag, _, _ in rooms) == len(result["rooms"])
    doors = [element for element in parser.elements if element[2][-1:] == ("doors",)]
    assert sum(tag == "line" for tag, _, _ in doors) == len(result["doors"])
    room, = rooms
    assert room[1]["fill-rule"] == "evenodd" and room[1]["d"].count("M ") == room[1]["d"].count(" Z") == 2
    assert any(attrs.get("transform") == "translate(0,220) scale(1,-1)" for _, attrs, _ in parser.elements)
    assert any(tag == "circle" and attrs["cy"] == "110" for tag, attrs, _ in parser.elements)
    assert any(attrs.get("d") == "M 10,108 A 2 2 0 1 1 8,110" for _, attrs, _ in parser.elements)
    assert all("data-display-approximation" not in attrs for _, attrs, _ in parser.elements)
    assert any(attrs.get("d") == "M 0,100 L 20,100 L 20,120 L 0,120 L 0,100 Z"
               for _, attrs, groups in parser.elements if groups[-1:] == ("primitives",))

    second_svg = tmp_path / "preview-second.svg"
    second = subprocess.run(
        [sys.executable, "-m", "fire_planner", "geometry", str(path), "--svg", str(second_svg)],
        check=False, capture_output=True,
    )
    assert original == path.read_bytes()
    assert second.returncode == 0
    assert completed.stdout == second.stdout
    assert svg.read_bytes() == second_svg.read_bytes()


def test_geometry_missing_layout_is_typed(tmp_path):
    path, _ = rect_plan_dxf(tmp_path)
    completed = subprocess.run(
        [sys.executable, "-m", "fire_planner", "geometry", str(path), "--layout", "Missing"],
        check=False, capture_output=True, text=True,
    )
    assert completed.returncode == 1
    assert json.loads(completed.stderr)["code"] == "DXF_LAYOUT_NOT_FOUND"


def _cli(path, *args):
    return subprocess.run([sys.executable, "-m", "fire_planner", "geometry", str(path), *args],
                          capture_output=True, text=True, check=False)


@pytest.mark.parametrize("alias", ["same", "symlink", "hardlink"])
def test_source_is_immutable(tmp_path, alias):
    source, _ = rect_plan_dxf(tmp_path)
    original = source.read_bytes()
    destination = tmp_path / "preview.svg"
    if alias == "same":
        destination = source
    elif alias == "symlink":
        destination.symlink_to(source)
    else:
        os.link(source, destination)
    result = _cli(source, "--svg", str(destination))
    assert result.returncode == 1 and json.loads(result.stderr)["code"] == "SVG_DESTINATION_IS_SOURCE"
    assert source.read_bytes() == original


def test_geometry_svg_semicircle(tmp_path):
    source, _ = bulge_polyline_dxf(tmp_path)
    svg = tmp_path / "bulge.svg"
    assert _cli(source, "--svg", str(svg)).returncode == 0
    parser = _SvgParser()
    parser.feed(svg.read_text())
    # CCW from the left: midpoint (500, -500) in the group's Y-up frame.
    assert [(tag, attrs["d"]) for tag, attrs, groups in parser.elements
            if groups[-1:] == ("primitives",)] == [("path", "M 0,0 A 500 500 0 0 1 1000,0")]


@pytest.mark.parametrize("kind", ["raster", "raster_text"])
def test_geometry_pdf_repeatable(tmp_path, kind):
    source = write_pdf(tmp_path / "sheet.pdf", (kind,))
    original = source.read_bytes()
    first, second = _cli(source), _cli(source, "--page", "1")
    assert first.returncode == second.returncode == 0 and first.stdout == second.stdout
    assert source.read_bytes() == original
    result = json.loads(first.stdout)
    assert {"rooms", "walls", "doors", "diagnostics", "omissions", "primitives", "fingerprint"} <= result.keys()
    assert result["sheet"] == "page:1" and result["scale_confirmed"] is False
    assert result["primitives"]["items"][0]["provenance"]["sheet_ref"] == "page:1"
    text = "Room 2" if kind == "raster_text" else ""
    assert result["primitives"]["count"] == 1 + len(text)
    items = result["primitives"]["items"]
    image, = (p for p in items if p["kind"] == "image_ref")
    assert image["bbox"] == [10, 10, 110, 110]
    chars = [p for p in items if p["kind"] == "text_anchor"]
    assert "".join(p["text"] for p in chars) == text
    # Fixture uses 12-point Helvetica at (20, 20). Widths and descent
    # are in thousandths of an em; no measurements from the extractor.
    x = 20
    for p, width in zip(chars, [722, 556, 556, 833, 278, 556]):
        end = x + 12 * width / 1000
        bottom = 20 - 12 * .207
        assert p["bbox"] == pytest.approx([x, bottom, end, bottom + 12])
        x = end
    assert [o["kind"] for o in result["omissions"]] == ([] if text else ["NO_TEXT_LAYER"])


def test_invalid_pdf_header_only(tmp_path):
    path = tmp_path / "broken.pdf"
    path.write_bytes(b"%PDF-1.7\ngarbage")
    result = _cli(path)
    assert result.returncode == 1 and json.loads(result.stderr)["code"] == "PDF_OPEN_FAILED"
    assert str(path) not in result.stderr


def test_geometry_semantic_filter_and_region_report_actual_keys(tmp_path):
    path, _ = rect_plan_dxf(tmp_path)
    result = _cli(path, "--semantic-filter", "--region", "0,0,1000,1000")
    assert result.returncode == 0
    payload = json.loads(result.stdout)
    assert "semantic" in payload
    counts = payload["semantic"]["counts"]
    assert sum(counts.values()) == payload["primitives"]["count"]
    assert "out_of_scope" in payload
    assert payload["out_of_scope"]["count"] >= 0


def test_geometry_semantic_filter_reports_relative_threshold(tmp_path):
    path, _ = rect_plan_dxf(tmp_path)
    result = _cli(path, "--semantic-filter")
    assert result.returncode == 0
    payload = json.loads(result.stdout)
    threshold = payload["semantic"]["symbol_threshold"]
    assert threshold["mode"] == "relative"
    assert threshold["value"] == pytest.approx(0.01)
    assert threshold["cutoff"] > 0
    assert payload["semantic"]["counts"]["structural"] > 0
