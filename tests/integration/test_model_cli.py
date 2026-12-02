import json
import subprocess
from pathlib import Path

import ezdxf
import pytest


def _source(tmp_path: Path) -> Path:
    path = tmp_path / "plan.dxf"
    doc = ezdxf.new("R2018")
    doc.header["$INSUNITS"] = 4
    space = doc.modelspace()
    for start, end in [
        ((0, 0), (10000, 0)), ((10000, 0), (10000, 4000)),
        ((10000, 4000), (0, 4000)), ((0, 4000), (0, 0)),
        ((5000, 0), (5000, 1550)), ((5000, 2450), (5000, 4000)),
    ]:
        space.add_line(start, end)
    doc.saveas(path)
    return path


def _run(path, *args):
    return subprocess.run(
        [".venv/bin/python", "-m", "fire_planner", "model", str(path), *args],
        capture_output=True, text=True, check=False,
    )


def _review(path, data, kinds=("room", "door")):
    decisions = [
        {"kind": kind, "candidate_id": cid, "action": "confirm", "payload": None,
         "note": "", "reviewer": "test", "decided_at": "2026-12-02T00:00:00Z"}
        for kind in kinds for cid in data["candidates"]["ids"][kind + "s"]
    ]
    target = path.parent / "review.json"
    target.write_text(json.dumps({"schema": "geometry-review-v1",
                                  "source_sha256": data["fingerprint"]["sha256"],
                                  "base_revision": 0, "decisions": decisions}))
    return target


def _sealed_source(tmp_path: Path) -> Path:
    path = tmp_path / "sealed.dxf"
    doc = ezdxf.new("R2018")
    doc.header["$INSUNITS"] = 4
    space = doc.modelspace()
    for start, end in [
        ((0, 0), (10000, 0)), ((10000, 0), (10000, 4000)),
        ((10000, 4000), (0, 4000)), ((0, 4000), (0, 0)),
        ((5000, 0), (5000, 4000)),
    ]:
        space.add_line(start, end)
    doc.saveas(path)
    return path


def test_model_requires_review_and_reports_candidates(tmp_path):
    result = _run(_source(tmp_path), "--min-door-width", "600", "--max-door-width", "1500")
    assert result.returncode == 2
    data = json.loads(result.stdout)
    assert data["status"] == "review_required"
    assert len(data["candidates"]["ids"]["rooms"]) == 2
    assert len(data["candidates"]["ids"]["doors"]) == 1


def test_confirmed_model_and_route_length(tmp_path):
    source = _source(tmp_path)
    first = _run(source, "--min-door-width", "600", "--max-door-width", "1500")
    candidates = json.loads(first.stdout)
    review = _review(source, candidates)
    result = _run(
        source, "--min-door-width", "600", "--max-door-width", "1500",
        "--review", str(review), "--metres-per-unit", "0.001",
        "--route-from", "1000,2000", "--route-to", "9000,2000",
    )
    assert result.returncode == 0
    data = json.loads(result.stdout)
    assert data["status"] == "model_ready"
    assert data["readiness"] == {"geometry": True, "routing": True, "normative": False}
    assert [pytest.approx(room["area_m2"], abs=1e-9) for room in data["model"]["rooms"]] == [20.0, 20.0]
    counts = data["model"]["counts"]
    assert counts["doors"] == 1
    assert data["route"]["reachable"] is True
    assert data["route"]["length_m"] == pytest.approx(8.0, abs=1e-9)
    segments = data["route"]["checked_segments"]
    assert [round(segment[2], 9) for segment in segments] == [1.5, 2.5, 2.5, 1.5]
    assert sum(segment[2] for segment in segments) == pytest.approx(8.0, abs=1e-9)


def test_sealed_wall_is_unreachable(tmp_path):
    source = _sealed_source(tmp_path)
    first = _run(source, "--min-door-width", "600", "--max-door-width", "1500")
    candidates = json.loads(first.stdout)
    assert candidates["candidates"]["ids"]["doors"] == []
    review = _review(source, candidates)
    result = _run(
        source, "--min-door-width", "600", "--max-door-width", "1500",
        "--review", str(review), "--metres-per-unit", "0.001",
        "--route-from", "1000,2000", "--route-to", "9000,2000",
    )
    assert result.returncode == 2
    data = json.loads(result.stdout)
    assert data["status"] == "model_partial"
    assert data["route"]["reachable"] is False
    assert data["route"]["reason"] == "NO_PATH"


def test_review_is_required_before_metrics(tmp_path):
    result = _run(_source(tmp_path), "--min-door-width", "600", "--max-door-width", "1500")
    assert result.returncode == 2
    data = json.loads(result.stdout)
    assert data.get("model") is None
    assert data["status"] == "review_required"


def test_scale_is_required_after_review(tmp_path):
    source = _source(tmp_path)
    first = json.loads(_run(source, "--min-door-width", "600", "--max-door-width", "1500").stdout)
    review = _review(source, first)
    result = _run(
        source, "--min-door-width", "600", "--max-door-width", "1500",
        "--review", str(review),
    )
    assert result.returncode == 2
    data = json.loads(result.stdout)
    assert data["status"] == "scale_required"
    assert data.get("model") is None


def test_source_is_immutable_and_stdout_is_stable(tmp_path):
    source = _source(tmp_path)
    before = source.read_bytes()
    first = json.loads(_run(source, "--min-door-width", "600", "--max-door-width", "1500").stdout)
    review = _review(source, first)
    args = (
        "--min-door-width", "600", "--max-door-width", "1500",
        "--review", str(review), "--metres-per-unit", "0.001",
    )
    one = _run(source, *args)
    two = _run(source, *args)
    assert one.returncode == two.returncode == 0
    one_payload = json.loads(one.stdout)
    two_payload = json.loads(two.stdout)
    one_runtime = one_payload["report"].pop("runtime_s")
    two_runtime = two_payload["report"].pop("runtime_s")
    assert isinstance(one_runtime, float) and one_runtime >= 0.0
    assert isinstance(two_runtime, float) and two_runtime >= 0.0
    assert one_payload == two_payload
    assert source.read_bytes() == before
    svg = _run(
        source, "--min-door-width", "600", "--max-door-width", "1500",
        "--review", str(review), "--metres-per-unit", "0.001", "--svg", str(source),
    )
    assert svg.returncode == 1
    assert json.loads(svg.stderr)["code"] == "SVG_DESTINATION_IS_SOURCE"
    assert source.read_bytes() == before


def test_svg_contains_rooms_and_route(tmp_path):
    source = _source(tmp_path)
    first = json.loads(_run(source, "--min-door-width", "600", "--max-door-width", "1500").stdout)
    review = _review(source, first)
    target = tmp_path / "out.svg"
    result = _run(
        source, "--min-door-width", "600", "--max-door-width", "1500",
        "--review", str(review), "--metres-per-unit", "0.001",
        "--route-from", "1000,2000", "--route-to", "9000,2000", "--svg", str(target),
    )
    assert result.returncode == 0
    markup = target.read_text()
    assert 'id="rooms"' in markup
    assert 'id="route"' in markup
    assert str(source.resolve()) not in markup
