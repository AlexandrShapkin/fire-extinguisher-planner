from io import BytesIO
import json
import subprocess

import pytest
from reportlab.pdfgen import canvas

from fire_planner.local import preview
from fire_planner.local.preview import build_preview
from fire_planner.local.adapter import confirm
from fire_planner.local.launcher import ProjectState, TraceInput


def test_pdf_preview_serializes_paired_diagonal_endpoints_in_top_left_frame():
    stream = BytesIO()
    pdf = canvas.Canvas(stream, pagesize=(200, 120))
    pdf.line(20, 30, 100, 90)
    pdf.line(20, 90, 100, 30)
    pdf.save()

    lines = [p for p in build_preview(stream.getvalue(), "diagonals.pdf", 1, None)["primitives"]
             if p["kind"] == "line"]

    assert sorted(lines, key=lambda line: line["y1"]) == [
        {"kind": "line", "x1": 20.0, "y1": 30.0, "x2": 100.0, "y2": 90.0},
        {"kind": "line", "x1": 20.0, "y1": 90.0, "x2": 100.0, "y2": 30.0},
    ]


def test_pdf_cropbox_raster_keeps_source_coordinates_aligned():
    stream = BytesIO()
    pdf = canvas.Canvas(stream, pagesize=(200, 120))
    pdf.line(40, 30, 100, 90)
    pdf.setFillColorRGB(1, 0, 0)
    pdf.rect(40, 40, 10, 10, fill=1, stroke=0)
    pdf.save()
    # PDFium renders the CropBox, while pdfplumber reports source coordinates
    # in the MediaBox frame.  The preview must reconcile those frames.
    data = stream.getvalue().replace(
        b"/MediaBox [ 0 0 200 120 ]",
        b"/MediaBox [ 0 0 200 120 ] /CropBox [ 30 20 130 100 ]",
    )
    preview_data = build_preview(data, "cropbox.pdf", 1, None)
    line = next(item for item in preview_data["primitives"] if item["kind"] == "line")
    assert line == {"kind": "line", "x1": 40.0, "y1": 90.0,
                    "x2": 100.0, "y2": 30.0}
    assert (preview_data["raster_width"], preview_data["raster_height"]) == (800, 480)
    import base64
    from PIL import Image
    raster = Image.open(BytesIO(base64.b64decode(
        preview_data["raster_data_uri"].split(",", 1)[1])))
    assert raster.getpixel((180, 280)) == (255, 0, 0)
    assert raster.getpixel((220, 280)) == (255, 255, 255)


def test_pdf_cropbox_fractional_bitmap_uses_pdfium_edge_rounding():
    import re
    stream = BytesIO()
    pdf = canvas.Canvas(stream, pagesize=(200.125, 120.125))
    pdf.setFillColorRGB(1, 0, 0)
    pdf.rect(40, 40, 10, 10, fill=1, stroke=0)
    pdf.save()
    data = re.sub(
        rb"/MediaBox\s+\[[^\]]+\]",
        b"/MediaBox [ 0 0 200.125 120.125 ] "
        b"/CropBox [ 30.125 20.125 130.25 100.25 ]",
        stream.getvalue(),
        count=1,
    )
    preview_data = build_preview(data, "fractional-cropbox.pdf", 1, None)
    assert preview_data["raster_width"] == 800


@pytest.mark.parametrize("rotation", [90, 180, 270])
def test_pdf_rejects_nonzero_intrinsic_rotation_before_preview(rotation):
    import re

    stream = BytesIO()
    pdf = canvas.Canvas(stream, pagesize=(200, 120))
    pdf.line(40, 30, 100, 90)
    pdf.save()
    data = re.sub(
        rb"/MediaBox\s+\[[^\]]+\]",
        b"/MediaBox [ 0 0 200 120 ] /CropBox [ 30 20 130 100 ]",
        stream.getvalue(),
        count=1,
    ).replace(b"/Rotate 0", f"/Rotate {rotation}".encode("ascii"), 1)

    with pytest.raises(ValueError, match=rf"Поворот страницы PDF {rotation}°.*без поворота"):
        build_preview(data, "rotated.pdf", 1, None)


@pytest.mark.parametrize("boxes", [
    (b"/MediaBox [ 0 0 200 120 ] /CropBox [ -10 20 130 100 ]",
     (180, 300)),
    (b"/MediaBox [ 20 10 220 130 ] /CropBox [ 30 20 130 100 ]",
     (100, 340)),
])
def test_pdfium_effective_crop_bounds_align_media_relative_source(boxes):
    import base64
    import re
    from PIL import Image

    stream = BytesIO()
    pdf = canvas.Canvas(stream, pagesize=(200, 120))
    pdf.setFillColorRGB(1, 0, 0)
    pdf.rect(40, 40, 10, 10, fill=1, stroke=0)
    pdf.save()
    data = re.sub(rb"/MediaBox\s+\[[^\]]+\]", boxes[0], stream.getvalue(), count=1)
    preview_data = build_preview(data, "effective-crop.pdf", 1, None)
    assert (preview_data["raster_width"], preview_data["raster_height"]) == (800, 480)
    raster = Image.open(BytesIO(base64.b64decode(
        preview_data["raster_data_uri"].split(",", 1)[1])))
    red_x, red_y = boxes[1]
    assert raster.getpixel((red_x, red_y)) == (255, 0, 0)
    assert raster.getpixel((red_x + 40, red_y)) == (255, 255, 255)


def test_shifted_mediabox_region_is_cropped_in_media_relative_frame():
    import base64
    import re
    from PIL import Image

    stream = BytesIO()
    pdf = canvas.Canvas(stream, pagesize=(200, 120))
    pdf.setFillColorRGB(1, 0, 0)
    pdf.rect(40, 40, 10, 10, fill=1, stroke=0)
    pdf.save()
    data = re.sub(
        rb"/MediaBox\s+\[[^\]]+\]",
        b"/MediaBox [ 20 10 220 130 ] /CropBox [ 30 20 130 100 ]",
        stream.getvalue(), count=1)
    preview_data = build_preview(data, "shifted-region.pdf", 1,
                                  {"x": 10, "y": 20, "w": 40, "h": 40})
    assert (preview_data["raster_width"], preview_data["raster_height"]) == (160, 160)
    raster = Image.open(BytesIO(base64.b64decode(
        preview_data["raster_data_uri"].split(",", 1)[1])))
    assert raster.getpixel((60, 100)) == (255, 0, 0)
    assert raster.getpixel((140, 100)) == (255, 255, 255)


def test_clipped_diagonal_round_trips_to_confirmed_source_frame():
    stream = BytesIO()
    pdf = canvas.Canvas(stream, pagesize=(200,120))
    pdf.line(20,30,100,90)
    pdf.save()
    pv = build_preview(stream.getvalue(), "crop.pdf", 1, {"x":40,"y":30,"w":40,"h":60})
    line, = pv["primitives"]
    assert line == {"kind":"line","x1":0,"y1":45,"x2":40,"y2":15}
    k = min(936/pv["width"], 536/pv["height"])
    ox, oy = (1000-pv["width"]*k)/2, (600-pv["height"]*k)/2
    geom = {axis+i: (ox if axis=="x" else oy)+line[axis+i]*k for axis in "xy" for i in "12"}
    state = ProjectState(name="test", source_sha256="a"*64, source_revision=1, source_preview=pv,
                         settings_revision=1, scale={**geom,"attested":True,"distance":2},
                         rooms=[{"id":"r","geometry":{"x":ox+1,"y":oy+1,"w":10,"h":10},
                                 "attributes":{"purpose":"office","category":"office","fire_class":"A"}}],
                         walls=[{"id":"w","geometry":geom}])
    request = TraceInput(reviewer="tester",scope="synthetic",decisions={"room:r":"confirm","wall:w":"confirm"})
    trace = json.loads(confirm(state,request,"test")["trace"])
    assert trace["walls"][0]["spans"] == [[[40,45],[80,75]]]
    assert trace["source"]["bbox"] == [40,30,80,90]
    assert trace["source"]["coordinate_frame"] == "pdf-page-y-up"


def test_preview_timeout_kills_worker(monkeypatch):
    class HangingProcess:
        pid = 1234
        returncode = None

        def communicate(self, timeout=None):
            if timeout == preview.PREVIEW_WORKER_TIMEOUT_SECONDS:
                raise subprocess.TimeoutExpired("preview", timeout)
            raise subprocess.TimeoutExpired("preview", timeout)

        def kill(self):
            self.killed = True

    process = HangingProcess()
    monkeypatch.setattr(preview.subprocess, "Popen", lambda *args, **kwargs: process)
    monkeypatch.setattr(preview.os, "killpg", lambda *args: None)
    with pytest.raises(ValueError, match="45 с"):
        build_preview(b"source", "plan.dxf", 1, None)


def test_preview_rejects_malformed_worker_result(monkeypatch):
    class FinishedProcess:
        returncode = 0

        def communicate(self, timeout=None):
            return None

    def fake_popen(arguments, **kwargs):
        result_path = preview.Path(arguments[-4])
        result_path.write_bytes(b"not-json")
        return FinishedProcess()

    monkeypatch.setattr(preview.subprocess, "Popen", fake_popen)
    with pytest.raises(ValueError, match="повреждён"):
        build_preview(b"source", "plan.dxf", 1, None)


def test_worker_result_read_is_bounded(monkeypatch):
    class Process:
        returncode = 0
        def communicate(self, timeout=None): pass

    def run(argv, **kwargs):
        preview.Path(argv[-4]).write_bytes(b"x" * 100)
        return Process()

    reads = []
    original = preview.Path.open
    def open_path(path, mode="r", *args, **kwargs):
        if path.name == "result.json" and mode == "rb":
            class Record(BytesIO):
                def read(self, size=-1):
                    reads.append(size)
                    return super().read(size)
            return Record(b"x"*100)
        return original(path, mode, *args, **kwargs)
    monkeypatch.setattr(preview.Path, "open", open_path)
    monkeypatch.setattr(preview, "MAX_PREVIEW_RESULT_BYTES", 32)
    monkeypatch.setattr(preview.subprocess, "Popen", run)
    with pytest.raises(ValueError, match="ограничение"):
        build_preview(b"%PDF-1.4\n", "plan.pdf", 1, None)
    assert reads == [33]


@pytest.fixture(scope="module")
def valid_worker_pdf():
    stream = BytesIO()
    pdf = canvas.Canvas(stream, pagesize=(20, 20)); pdf.line(1,2,3,4); pdf.save()
    data = stream.getvalue()
    return data, build_preview(data, "plan.pdf", 1, None)


@pytest.mark.parametrize("changes", [
    {"format":"dxf"}, {"source_sha256":"0"*64}, {"page":True}, {"page":2},
    {"width":0}, {"height":1e300}, {"height":float("nan")}, {"source_frame":"wrong"},
    {"region":{"x":1,"y":0,"w":20,"h":20}}, {"truncated":1},
    {"primitives":[{"kind":"text","x":0,"y":0,"text":"x"*8193}]},
    {"primitives":[{"kind":"polyline","closed":False,"points":[[1,2],[True,2]]}]},
    {"omissions":[{"kind":"unsupported","count":0,"reason":"missing"}]},
    {"omissions":[{"code":"X","severity":{},"message":"invalid"}]},
    {"raster_width":9999999}, {"raster_height":1}, {"raster_data_uri":"data:image/png;base64,AAAA"},
    {"raster_data_uri":"data:image/png;base64,!"}
])
def test_rejects_invalid_worker_content(monkeypatch, valid_worker_pdf, changes):
    data, valid = valid_worker_pdf
    class Process:
        returncode = 0
        def communicate(self, timeout=None): pass
    def run(argv, **kwargs):
        preview.Path(argv[-4]).write_text(json.dumps({**valid, **changes}), encoding="utf-8")
        return Process()
    monkeypatch.setattr(preview.subprocess, "Popen", run)
    with pytest.raises(ValueError):
        build_preview(data, "plan.pdf", 1, None)


def test_skew_hatch_and_inert_text_in_report(tmp_path):
    import ezdxf
    import xml.etree.ElementTree as ET
    from fire_planner.local.launcher import _source_svg

    doc = ezdxf.new()
    model = doc.modelspace()
    model.add_hatch().paths.add_polyline_path([(0,2),(2,0),(5,3),(3,5)], is_closed=True)
    model.add_text("<label>", dxfattribs={"insert":(2,2),"height":1})
    path = tmp_path / "skew.dxf"
    doc.saveas(path)
    pv = build_preview(path.read_bytes(), path.name, 1, None)
    state = ProjectState(name="test", source_preview=pv, result={})
    svg = ET.fromstring(_source_svg(state, {}))
    poly = svg.find("{*}polygon")
    assert poly is not None
    assert [[float(n) for n in p.split(",")] for p in poly.get("points").split()] == [
        [0,3],[2,5],[5,2],[3,0],[0,3]]
    assert svg.find("{*}text").text == "<label>" and svg.find(".//{*}label") is None


def test_dxf_crop_uses_native_signed_origin_not_bbox_offsets(tmp_path):
    import ezdxf
    doc = ezdxf.new()
    doc.modelspace().add_line((-10,-20), (10,20))
    path = tmp_path / "signed.dxf"
    doc.saveas(path)
    region = {"x":-4.1,"y":-2.2,"w":5.3,"h":4.4}
    pv = build_preview(path.read_bytes(), path.name, 1, region)
    assert pv["region"] == region and pv["width"] == region["w"] and pv["height"] == region["h"]
    with pytest.raises(ValueError, match="вне страницы"):
        build_preview(path.read_bytes(), path.name, 1, {**region,"x":9})


@pytest.mark.parametrize("limit,update", [
    ("MAX_PRIMITIVES", {"primitives":[{"kind":"line","x1":0,"x2":1,"y1":0,"y2":1}]*3}),
    ("MAX_VERTICES", {"primitives":[{"kind":"polyline","closed":False,"points":[[0,0]]*3}]}),
    ("MAX_PRIMITIVES", {"omissions":[{"kind":"X","count":1,"reason":"unsupported"}]*3}),
    ("MAX_RENDER_BYTES", {}),
])
def test_nested_worker_limits(monkeypatch, valid_worker_pdf, limit, update):
    _, valid = valid_worker_pdf
    monkeypatch.setattr(preview, limit, 2)
    with pytest.raises(ValueError):
        preview._validate_result({**valid, **update}, "pdf", 1, None)


@pytest.mark.parametrize("encoded", [b"["*2000+b"]"*2000, b"9"*10000], ids=["deep-array","large-int"])
def test_json_parser_limits_are_typed_failures(monkeypatch, encoded):
    class Process:
        returncode = 0
        def communicate(self, timeout=None): pass
    def run(argv, **kwargs):
        preview.Path(argv[-4]).write_bytes(encoded)
        return Process()
    monkeypatch.setattr(preview.subprocess, "Popen", run)
    # Depending on interpreter recursion limits, a deep array either fails
    # during parsing or parses and is rejected as the wrong top-level type.
    with pytest.raises(ValueError, match="повреждён|недопустимую форму"):
        build_preview(b"plan", "plan.dxf", 1, None)
