import json
import os
import pytest
from html.parser import HTMLParser
import subprocess
import sys

from fixtures.geometry_factory import rect_plan_dxf, svg_plan_dxf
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
        check=False, capture_output=True, text=True,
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

    second_svg = tmp_path / "preview-second.svg"
    second = subprocess.run(
        [sys.executable, "-m", "fire_planner", "geometry", str(path), "--svg", str(second_svg)],
        check=False, capture_output=True, text=True,
    )
    assert original == path.read_bytes()
    assert second.returncode == 0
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


def test_geometry_pdf_repeatable(tmp_path):
    source = write_pdf(tmp_path / "sheet.pdf", ("raster",))
    first, second = _cli(source), _cli(source, "--page", "1")
    assert first.returncode == second.returncode == 0 and first.stdout == second.stdout
    result = json.loads(first.stdout)
    assert {"rooms", "walls", "doors", "diagnostics", "omissions", "primitives", "fingerprint"} <= result.keys()
    assert result["sheet"] == "page:1" and result["scale_confirmed"] is False
    assert result["primitives"]["items"][0]["provenance"]["sheet_ref"] == "page:1"
    assert [o["kind"] for o in result["omissions"]] == ["NO_TEXT_LAYER"]


def test_invalid_pdf_header_only(tmp_path):
    path = tmp_path / "broken.pdf"
    path.write_bytes(b"%PDF-1.7\ngarbage")
    result = _cli(path)
    assert result.returncode == 1 and json.loads(result.stderr)["code"] == "PDF_OPEN_FAILED"
    assert str(path) not in result.stderr
