import ezdxf
import pytest

from fire_planner.cad.diagnostics import CadFailure
from fire_planner.cad.dxf_reader import read_dxf


def test_read_valid(tmp_path):
    path = tmp_path / "synthetic.dxf"
    ezdxf.new("R2018").saveas(path)
    original = path.read_bytes()
    assert read_dxf(path).dxfversion == "AC1032"
    assert path.read_bytes() == original


def test_read_bad(tmp_path):
    path = tmp_path / "bad.dxf"
    path.write_bytes(b"not a DXF")
    for source in (path, tmp_path / "missing.dxf"):
        with pytest.raises(CadFailure) as exc:
            read_dxf(source)
        assert exc.value.code == "DXF_READ_FAILED"
