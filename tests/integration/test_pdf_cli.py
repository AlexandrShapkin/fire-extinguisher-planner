import json
import subprocess
import sys

from fixtures.pdf_factory import write_pdf


def test_pdf_cli(tmp_path):
    path = write_pdf(tmp_path / "example.pdf", ("vector", "raster"))
    before = path.read_bytes()
    result = subprocess.run(
        [sys.executable, "-m", "fire_planner", "inspect-pdf", str(path)],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)
    assert data["format"] == "pdf"
    assert data["status"] == "inventory_only"
    assert data["inventory"]["scale_confirmed"] is False
    assert [p["content_kind"] for p in data["inventory"]["pages"]] == ["vector", "raster"]
    assert path.read_bytes() == before


def test_non_pdf(tmp_path):
    path = tmp_path / "fake.pdf"
    path.write_bytes(b"not PDF")
    result = subprocess.run(
        [sys.executable, "-m", "fire_planner", "inspect-pdf", str(path)],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 1
    assert json.loads(result.stderr)["code"] == "PDF_FORMAT_REQUIRED"
