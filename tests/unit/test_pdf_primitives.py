import hashlib
from pathlib import Path

import pdfplumber
import pytest
from fixtures.pdf_factory import write_pdf
from fire_planner.cad.diagnostics import CadFailure
from fire_planner.cad.probe import SourceFormat
from fire_planner.geometry.pdf_primitives import extract_pdf_primitives
from fire_planner.geometry.raw_types import Confidence, RawBoundaryLoop, RawImageRef, RawSegment, SourceId


def _source(path: Path) -> SourceId:
    return SourceId(SourceFormat.PDF, hashlib.sha256(path.read_bytes()).hexdigest(), "page:1")


def test_vector_counts_and_y_up_are_deterministic(tmp_path):
    path = write_pdf(tmp_path / "vector.pdf", ("vector",))
    with pdfplumber.open(path) as pdf:
        page = pdf.pages[0]
        result = extract_pdf_primitives(page, region_bbox=(0, 0, page.width, page.height), source=_source(path))
        again = extract_pdf_primitives(page, region_bbox=(0, 0, page.width, page.height), source=_source(path))
    assert result == again
    assert sum(isinstance(p, RawSegment) for p in result.primitives) == 1
    assert sum(isinstance(p, RawBoundaryLoop) for p in result.primitives) == 1
    assert result.primitives[0].provenance.transform_chain[0].apply((20, 180)) == (20.0, 20.0)
    line = next(p for p in result.primitives if isinstance(p, RawSegment))
    assert (line.start, line.end) == ((20., 20.), (140., 100.))


def test_common_coordinates_and_curve_omission(tmp_path):
    from reportlab.pdfgen.canvas import Canvas
    from fire_planner.geometry.raw_types import bounding_box

    path = tmp_path / "geometry.pdf"
    canvas = Canvas(str(path), pagesize=(200, 200))
    canvas.rect(50, 50, 100, 50)
    canvas.line(140, 20, 20, 100)
    canvas.bezier(0, 0, 0, 20, 20, 20, 20, 0)
    canvas.save()
    with pdfplumber.open(path) as pdf:
        page = pdf.pages[0]
        assert page.rects[0]["top"] == 100 and page.rects[0]["y0"] == 50
        assert len(page.curves[0]["path"][1]) == 4  # command plus both controls and endpoint
        result = extract_pdf_primitives(page, region_bbox=(10, 10, 190, 190), source=_source(path))
    assert len(result.primitives) == 2
    line = next(p for p in result.primitives if isinstance(p, RawSegment))
    rectangle = next(p for p in result.primitives if isinstance(p, RawBoundaryLoop))
    assert (line.start, line.end) == ((140., 20.), (20., 100.))
    assert bounding_box(rectangle) == (50., 50., 150., 100.)
    assert [(o.kind, o.count) for o in result.omissions if "CURVE" in o.kind] == [("PDF_CURVE_UNSUPPORTED", 1)]


def test_region_and_raster_omissions(tmp_path):
    path = write_pdf(tmp_path / "raster.pdf", ("raster",))
    with pdfplumber.open(path) as pdf:
        page = pdf.pages[0]
        result = extract_pdf_primitives(page, region_bbox=(0, 0, 5, 5), source=_source(path))
        assert not result.primitives
        assert any(o.kind == "OUTSIDE REGION" for o in result.omissions)
        full = extract_pdf_primitives(page, region_bbox=(0, 0, page.width, page.height), source=_source(path))
        assert any(isinstance(p, RawImageRef) for p in full.primitives)
        assert any(o.kind == "NO_TEXT_LAYER" for o in full.omissions)


def test_invalid_region_and_rotation(tmp_path):
    path = write_pdf(tmp_path / "rotated.pdf", ("rotated",))
    with pdfplumber.open(path) as pdf:
        page = pdf.pages[0]
        with pytest.raises(CadFailure) as error:
            extract_pdf_primitives(page, region_bbox=(-1, 0, page.width, page.height), source=_source(path))
        assert error.value.code == "PDF_REGION_OUT_OF_PAGE"
        result = extract_pdf_primitives(page, region_bbox=(0, 0, page.width, page.height), source=_source(path))
        assert any(d.code == "PDF_PAGE_ROTATED" and d.severity.value == "INFO" for d in result.diagnostics)
        assert all(p.provenance.confidence is Confidence.DERIVED for p in result.primitives)
