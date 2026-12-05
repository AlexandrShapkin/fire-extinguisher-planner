"""Small executable model/place smoke demo (all files are temporary)."""
from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

if importlib.util.find_spec("ezdxf") is None:
    raise SystemExit("demo dependencies are unavailable in the active interpreter")

import ezdxf
from fire_planner.cli.model_pipeline import build_reviewed_model
from fire_planner.placement import DeviceProfile, PlacementConstraints, PlacementSolution
from fire_planner.placement import protected_regions, sample_candidates, verify_placement


def main() -> None:
    root = Path(tempfile.mkdtemp(prefix="fire-planner-demo-"))
    try:
        dxf = root / "two-room.dxf"
        doc = ezdxf.new("R2010")
        model = doc.modelspace()
        for a, b in [
            ((0, 0), (10000, 0)), ((10000, 0), (10000, 4000)),
            ((10000, 4000), (0, 4000)), ((0, 4000), (0, 0)),
            ((5000, 0), (5000, 1550)), ((5000, 2450), (5000, 4000)),
        ]:
            model.add_line(a, b)
        doc.saveas(dxf)
        base = [sys.executable, "-m", "fire_planner"]
        probe = subprocess.run(base + ["model", str(dxf)], text=True, capture_output=True)
        discovered = json.loads(probe.stdout)
        review = root / "review.json"
        decisions = [
            {"kind": kind, "candidate_id": cid, "action": "confirm",
             "payload": None, "note": "", "reviewer": "demo", "decided_at": ""}
            for kind in ("room", "door")
            for cid in discovered["candidates"]["ids"][f"{kind}s"]
        ]
        review.write_text(json.dumps({"schema": "geometry-review-v1",
            "source_sha256": discovered["fingerprint"]["sha256"], "base_revision": 0,
            "decisions": decisions}), encoding="utf-8")
        attrs = root / "attributes.json"
        attrs.write_text(json.dumps({rid: {"fire_classes": ["A"]}
            for rid in discovered["candidates"]["ids"]["rooms"]}), encoding="utf-8")
        profile = root / "demo-test-profile.json"
        profile.write_text(json.dumps({
            "profile_id": "demo-test-profile", "device_type": "extinguisher",
            "fire_classes": ["A"], "provenance": "experimental",
            "max_mount_height_m": 1.5, "rank": "1A",
        }), encoding="utf-8")
        model_result = subprocess.run(base + ["model", str(dxf), "--review", str(review),
            "--attributes-json", str(attrs), "--metres-per-unit", "0.001",
            "--route-from", "1000,2000", "--route-to", "9000,2000"],
            text=True, capture_output=True)
        assert model_result.returncode == 0, model_result.stderr + model_result.stdout
        model_payload = json.loads(model_result.stdout)
        route_length = model_payload["route"]["length_m"]
        assert route_length == 8.0, route_length
        place_args = base + ["place", str(dxf), "--review", str(review),
            "--attributes-json", str(attrs), "--metres-per-unit", "0.001",
            "--profile-json", str(profile),
            "--spacing-m", "2"]
        place_result = subprocess.run(place_args + ["--max-distance-m", "15"],
            text=True, capture_output=True)
        assert place_result.returncode == 0, place_result.stderr + place_result.stdout
        feasible = json.loads(place_result.stdout)
        assert feasible["status"] == "placement_valid"
        assert len(feasible["placement"]["selected"]) >= 1
        assert feasible["verification"]["valid"] is True
        print(f"feasible: exit={place_result.returncode} "
              f"selected={len(feasible['placement']['selected'])} route_length_m={route_length:.3f}")

        impossible = subprocess.run(place_args + ["--max-distance-m", "0.05"],
                                    text=True, capture_output=True)
        assert impossible.returncode == 2, impossible.stdout
        infeasible = json.loads(impossible.stdout)
        assert infeasible["status"] == "placement_infeasible"
        assert infeasible["placement"]["uncovered"]
        assert any(issue["code"] == "UNCOVERED_REGION"
                   for issue in infeasible["verification"]["issues"])
        print(f"infeasible: exit={impossible.returncode} "
              f"uncovered={len(infeasible['placement']['uncovered'])} "
              "issue=UNCOVERED_REGION")

        model = build_reviewed_model(dxf, review=review, metres_per_unit=0.001,
                                     attributes=attrs)
        tampered_report = verify_placement(
            PlacementSolution(("tampered:unknown-candidate",), (), 1, "tampered",
                              "demo-test-profile"),
            model=model,
            profile=DeviceProfile("demo-test-profile", "extinguisher", 15, 1.5,
                                  frozenset({"A"}), "1A", "experimental"),
            candidates=sample_candidates(model, spacing_m=2),
            protected=protected_regions(model, spacing_m=2),
            constraints=PlacementConstraints(max_mount_height_m=1.5),
        )
        assert tampered_report.valid is False
        assert any(issue.code == "UNKNOWN_CANDIDATE" for issue in tampered_report.issues)
        print("tampered: verifier_valid=False issue=UNKNOWN_CANDIDATE")
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    main()
