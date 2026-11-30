import pytest

from fire_planner.cad.diagnostics import CadFailure
from fire_planner.cad.probe import SourceFormat, probe


@pytest.mark.parametrize("data,expected,signature", [
    (b"AC1032\x00fixture", SourceFormat.DWG, "AC1032"),
    (b"AC1027", SourceFormat.DWG, "AC1027"),
    (b"AutoCAD Binary DXF\r\n\x1a\x00fixture", SourceFormat.DXF, None),
    (b"  0\r\nSECTION\r\n  2\r\nHEADER\r\n", SourceFormat.DXF, None),
    (b"\xef\xbb\xbf\n0\nSECTION\n", SourceFormat.DXF, None),
    (b"%PDF-1.7\n", SourceFormat.PDF, None),
    (b"%PDF-2.0\r\n", SourceFormat.PDF, None),
    (b"%PDF-invalid", SourceFormat.UNKNOWN, None),
    (b"AC1099", SourceFormat.UNKNOWN, None),
    (b"not CAD", SourceFormat.UNKNOWN, None),
    (b"", SourceFormat.UNKNOWN, None),
])
def test_probe(tmp_path, data, expected, signature):
    path = tmp_path / "misleading.dwg"
    path.write_bytes(data)
    result = probe(path)
    assert result.format is expected
    assert result.dwg_signature == signature
    assert result.fingerprint.size_bytes == len(data)
    assert path.read_bytes() == data


def test_read_error(tmp_path):
    path = tmp_path / "private-name"
    with pytest.raises(CadFailure) as failure:
        probe(path)
    assert failure.value.code == "SOURCE_READ_FAILED"
    assert "private-name" not in str(failure.value)
