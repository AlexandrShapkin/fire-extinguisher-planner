import hashlib
import json
import os
import sys
from pathlib import Path

import pytest

from fixtures.cad_factory import write_rect_plan
from fire_planner import __main__


def test_inspect_dxf_is_stable_and_preserves_source(tmp_path, capsys):
    path = write_rect_plan(tmp_path / "plan.dxf", insunits=4, units_per_m=10)
    original = path.read_bytes()
    assert __main__.main(["inspect", str(path)]) == 0
    first = capsys.readouterr().out
    assert __main__.main(["inspect", str(path)]) == 0
    second = capsys.readouterr().out
    data = json.loads(first)
    assert first == second
    assert data["status"] == "inventory_only"
    assert data["inventory"]["dxf_version"] == "AC1032"
    assert data["inventory"]["insunits"] == 4
    assert path.read_bytes() == original
    assert data["fingerprint"]["sha256"] == hashlib.sha256(original).hexdigest()


def test_inspect_pdf_is_explicitly_unsupported(tmp_path, capsys):
    path = tmp_path / "source.pdf"
    path.write_bytes(b"%PDF-1.7\n")
    assert __main__.main(["inspect", str(path)]) == 2
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "unsupported_input"
    assert result["diagnostics"][0]["code"] == "INSPECT_USE_PDF_COMMAND"


def test_inspect_missing_source_is_failure(tmp_path, capsys):
    assert __main__.main(["inspect", str(tmp_path / "missing.dxf")]) == 1
    assert json.loads(capsys.readouterr().err)["code"] == "SOURCE_READ_FAILED"


@pytest.mark.skipif(os.name == "nt", reason="POSIX converter script")
def test_inspect_dwg_with_converter(tmp_path, capsys):
    dwg = tmp_path / "plan.dwg"
    original = b"AC1032 synthetic"
    dwg.write_bytes(original)
    script = tmp_path / "fake-oda"
    script.write_text(f"#!{sys.executable}\n" + """import ezdxf, sys
from pathlib import Path
source = next(Path(sys.argv[1]).iterdir())
doc = ezdxf.new("R2018")
doc.modelspace().add_line((0, 0), (1, 0))
doc.saveas(Path(sys.argv[2]) / (source.stem + ".dxf"))
""")
    script.chmod(0o755)
    out = tmp_path / "output"
    assert __main__.main(["inspect", str(dwg), "--oda-executable", str(script),
                          "--oda-version", "test-1", "--output-dir", str(out),
                          "--timeout-s", "10"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["conversion"]["converter_version"] == "test-1"
    assert Path(data["output_path"]) == out / "plan.dxf"
    assert Path(data["output_path"]).is_file()
    assert dwg.read_bytes() == original


def test_inspect_dwg_without_converter(tmp_path, capsys):
    source = tmp_path / "plan.dwg"
    source.write_bytes(b"AC1032")
    assert __main__.main(["inspect", str(source)]) == 1
    assert json.loads(capsys.readouterr().err)["code"] == "ODA_NOT_CONFIGURED"
