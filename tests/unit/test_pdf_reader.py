import pytest
from reportlab.lib.pdfencrypt import StandardEncryption

from fixtures.pdf_factory import write_pdf
from fire_planner.cad.diagnostics import CadFailure
from fire_planner.pdf.reader import inspect_pdf


def test_multipage_content(tmp_path):
    path = write_pdf(tmp_path / "synthetic.pdf",
                     ("vector", "raster", "mixed", "text_only", "empty", "raster_text", "rotated"))
    original = path.read_bytes()
    result = inspect_pdf(path)
    assert [p.content_kind.value for p in result.pages] == [
        "vector", "raster", "mixed", "text_only", "empty", "raster", "vector"
    ]
    assert [p.page_number for p in result.pages] == list(range(1, 8))
    assert result.pages[0].width_pdf_units == 300
    assert result.pages[-1].rotation == 90
    assert result.scale_confirmed is False
    assert path.read_bytes() == original


def test_limits(tmp_path):
    path = write_pdf(tmp_path / "limits.pdf", ("vector", "empty"))
    for options, code in [
        ({"max_pages": 1}, "PDF_PAGE_LIMIT"),
        ({"max_file_bytes": 10}, "PDF_FILE_LIMIT"),
    ]:
        with pytest.raises(CadFailure) as failure:
            inspect_pdf(path, **options)
        assert failure.value.code == code


def test_bad_pdf(tmp_path):
    path = tmp_path / "bad.pdf"
    path.write_bytes(b"%PDF-1.7\ninvalid")
    with pytest.raises(CadFailure) as failure:
        inspect_pdf(path)
    assert failure.value.code == "PDF_READ_FAILED"


def test_password_protected(tmp_path):
    path = write_pdf(tmp_path / "protected.pdf", ("vector",),
                     encrypt=StandardEncryption("secret", ownerPassword="owner"))
    with pytest.raises(CadFailure) as failure:
        inspect_pdf(path)
    assert failure.value.code == "PDF_PASSWORD_REQUIRED"
