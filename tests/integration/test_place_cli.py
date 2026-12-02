import json
import hashlib
import subprocess
import sys
from pathlib import Path


def _write_two_room_dxf(path):
    path.write_text(
        """0
SECTION
2
ENTITIES
0
LINE
8
0
10
0
20
0
11
5000
21
0
0
LINE
8
0
10
5000
20
0
11
5000
21
1550
0
LINE
8
0
10
5000
20
2450
11
5000
21
4000
0
LINE
8
0
10
5000
20
4000
11
0
21
4000
0
LINE
8
0
10
0
20
4000
11
0
21
0
0
LINE
8
0
10
5000
20
0
11
10000
21
0
0
LINE
8
0
10
10000
20
0
11
10000
21
4000
0
LINE
8
0
10
10000
20
4000
11
5000
21
4000
0
ENDSEC
0
EOF
""",
        encoding="utf-8",
    )


def test_place_cli_reports_cad_failure_as_json(tmp_path):
    result = subprocess.run(
        [sys.executable, "-m", "fire_planner", "place", str(tmp_path / "missing.dxf"),
         "--review", str(tmp_path / "review.json"), "--metres-per-unit", "1"],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 1
    assert json.loads(result.stderr)["code"] == "SOURCE_READ_FAILED"


def _run_two_room_placement(tmp_path, max_distance, profile=None):
    source = tmp_path / "two-room.dxf"
    _write_two_room_dxf(source)
    fingerprint = hashlib.sha256(source.read_bytes()).hexdigest()
    review = tmp_path / "review.json"
    review.write_text(json.dumps({
        "schema": "geometry-review-v1",
        "source_sha256": fingerprint,
        "base_revision": 0,
        "decisions": [
            {
                "kind": kind,
                "candidate_id": f"{kind}:{fingerprint[:12]}:Model:{index}",
                "action": "confirm",
                "payload": None,
                "note": "",
                "reviewer": "test",
                "decided_at": "2026-12-02T00:00:00Z",
            }
            for kind, count in (("room", 2), ("wall", 6), ("door", 1))
            for index in range(count)
        ],
    }), encoding="utf-8")
    attributes = tmp_path / "attributes.json"
    attributes.write_text(json.dumps({
        f"room:{fingerprint[:12]}:Model:0": {"fire_classes": ["A"]},
        f"room:{fingerprint[:12]}:Model:1": {"fire_classes": ["A"]},
    }), encoding="utf-8")
    command = [
            sys.executable, "-m", "fire_planner", "place", str(source),
            "--metres-per-unit", "0.001", "--spacing-m", "2",
            "--max-distance-m", str(max_distance),
            "--review", str(review),
            "--attributes-json", str(attributes),
        ]
    if profile is not None:
        profile_path = tmp_path / "profile.json"
        profile_path.write_text(json.dumps(profile), encoding="utf-8")
        command.extend(["--profile-json", str(profile_path)])
    return subprocess.run(command,
        capture_output=True, text=True, check=False,
    )


def test_feasible_placement_is_valid(tmp_path):
    result = _run_two_room_placement(tmp_path, 15)
    payload = json.loads(result.stdout)
    assert result.returncode == 0
    assert payload["status"] == "placement_valid"
    assert len(payload["placement"]["selected"]) == 1
    assert payload["placement"]["uncovered"] == []
    assert payload["verification"]["valid"] is True
    assert payload["verification"]["issues"] == []


def test_tight_max_distance_is_infeasible_with_uncovered_regions(tmp_path):
    result = _run_two_room_placement(tmp_path, 0.05)
    payload = json.loads(result.stdout)
    assert result.returncode == 2
    assert payload["status"] == "placement_infeasible"
    assert payload["placement"]["selected"] == []
    assert payload["placement"]["uncovered"]
    assert payload["verification"]["valid"] is False
    assert any(issue["code"] == "UNCOVERED_REGION"
               for issue in payload["verification"]["issues"])


def test_profile_requires_explicit_classes_and_provenance(tmp_path):
    missing = _run_two_room_placement(tmp_path, 15, {"provenance": "certified"})
    assert missing.returncode == 1
    assert json.loads(missing.stderr)["code"] == "PROFILE_UNSPECIFIED"
    experimental = _run_two_room_placement(
        tmp_path, 15, {"fire_classes": ["A"], "provenance": "experimental"})
    payload = json.loads(experimental.stdout)
    assert experimental.returncode == 0
    assert payload["verification"]["compliance_authorized"] is False
    assert "EXPERIMENTAL_PROFILE" in payload["verification"]["diagnostics"]


def test_model_command_uses_shared_pipeline():
    source = Path("src/fire_planner/cli/model_command.py").read_text(encoding="utf-8")
    assert "build_building_model(" not in source
    assert "build_metric_model(" in source
