from io import BytesIO
import json

from reportlab.pdfgen import canvas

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


def test_clipped_diagonal_round_trips_to_confirmed_source_frame():
    stream = BytesIO()
    pdf = canvas.Canvas(stream, pagesize=(200,120))
    pdf.line(20,30,100,90)
    pdf.save()
    pv = build_preview(stream.getvalue(), "crop.pdf", 1, {"x":40,"y":30,"w":40,"h":60})
    line, = pv["primitives"]
    assert line == {"kind":"line","x1":0,"y1":45,"x2":40,"y2":15}
    k = min(900/pv["width"], 500/pv["height"])
    geom = {axis+i: (40 if axis=="x" else 60)+line[axis+i]*k for axis in "xy" for i in "12"}
    state = ProjectState(name="test", source_sha256="a"*64, source_revision=1, source_preview=pv,
                         settings_revision=1, scale={**geom,"attested":True,"distance":2},
                         rooms=[{"id":"r","geometry":{"x":40,"y":60,"w":10,"h":10},
                                 "attributes":{"purpose":"office","category":"office","fire_class":"A"}}],
                         walls=[{"id":"w","geometry":geom}])
    request = TraceInput(reviewer="tester",scope="synthetic",decisions={"room:r":"confirm","wall:w":"confirm"})
    trace = json.loads(confirm(state,request,"test")["trace"])
    assert trace["walls"][0]["spans"] == [[[40,75],[80,45]]]
    assert trace["source"]["bbox"] == [40,30,80,90]
    assert trace["source"]["coordinate_frame"] == "pdf-page-top-left-points"
