import hashlib
import json
import subprocess
import sys

import ezdxf
import pytest


def run_probe(path):
    return subprocess.run(
        [sys.executable, "-m", "fire_planner", "probe", str(path)],
        capture_output=True, text=True, check=False,
    )


@pytest.mark.parametrize("data,fmt,signature,code", [
    (b"AC1032\x00test", "dwg", "AC1032", 0),
    (b"%PDF-1.7\n", "pdf", None, 0),
    (b"random", "unknown", None, 2),
    (b"", "unknown", None, 2),
])
def test_probe_cli(tmp_path, data, fmt, signature, code):
    path = tmp_path / "arbitrary name.dwg"
    path.write_bytes(data)
    result = run_probe(path)
    assert result.returncode == code
    assert not result.stderr
    assert json.loads(result.stdout) == {
        "format": fmt, "dwg_signature": signature,
        "sha256": hashlib.sha256(data).hexdigest(), "size_bytes": len(data),
    }
    assert path.read_bytes() == data


def test_probe_real_generated_dxf(tmp_path):
    path = tmp_path / "synthetic.dxf"
    ezdxf.new("R2018").saveas(path)
    result = run_probe(path)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["format"] == "dxf"


def test_probe_missing(tmp_path):
    result = run_probe(tmp_path / "private-source")
    assert result.returncode == 1
    assert not result.stdout
    assert json.loads(result.stderr)["code"] == "SOURCE_READ_FAILED"
    assert "private-source" not in result.stderr
