"""End-to-end deterministic placement command."""
from __future__ import annotations

import contextlib
import json
import os
import sys
from pathlib import Path

from fire_planner.cad.diagnostics import CadFailure
from fire_planner.placement import (
    DeviceProfile, build_distance_matrix, coverage_matrix, exhaustive_cover,
    greedy_cover, protected_regions, sample_candidates, verify_placement,
)


def _profile(path: Path | None, max_distance: float) -> DeviceProfile:
    data = {}
    if path is not None:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise CadFailure("PROFILE_INVALID", "profile JSON cannot be read") from exc
    if isinstance(data, list):
        data = data[0] if data else {}
    if not isinstance(data, dict):
        raise CadFailure("PROFILE_INVALID", "profile JSON must contain an object")
    classes = data.get("fire_classes", data.get("classes", ("A", "B", "C", "D", "E", "F")))
    if isinstance(classes, str):
        classes = (classes,)
    try:
        return DeviceProfile(
            str(data.get("profile_id", "default")),
            str(data.get("device_type", "extinguisher")),
            float(data.get("max_distance_m", max_distance)),
            float(data.get("max_mount_height_m", 1.5)),
            frozenset(str(c) for c in classes),
            str(data.get("rank", "1A")),
        )
    except (TypeError, ValueError) as exc:
        raise CadFailure("PROFILE_INVALID", "profile fields are invalid") from exc


def _append_svg(path: Path, source: Path, candidates, selected, uncovered) -> None:
    if path.resolve() == source.resolve() or (path.exists() and os.path.samefile(path, source)):
        raise CadFailure("SVG_DESTINATION_IS_SOURCE", "refusing to overwrite the source with the preview")
    if not path.exists():
        return
    text = path.read_text(encoding="utf-8")
    def circles(items, cls):
        return "".join(
            f'<circle class="{cls}" data-id="{i}" cx="{p[0]:.6g}" cy="{p[1]:.6g}" r="0.12"/>'
            for i, p in items
        )
    cmap = {c.candidate_id: c for c in candidates}
    selected_items = ((i, cmap[i].point_m) for i in selected if i in cmap)
    uncovered_items = ((i, r.points[0]) for i, r in uncovered if r.points)
    extra = (
        '<g id="placement-candidates">' + circles(((c.candidate_id, c.point_m) for c in candidates), "candidate") + "</g>"
        '<g id="placement-selected">' + circles(selected_items, "selected") + "</g>"
        '<g id="placement-routes"></g>'
        '<g id="placement-uncovered">' + circles(uncovered_items, "uncovered") + "</g>"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text.replace("</svg>", extra + "</svg>"), encoding="utf-8")


def run_place(path: Path, *, review=None, metres_per_unit=None, profile_json=None,
              spacing_m=2.0, max_distance_m=30.0, min_per_floor=None, svg=None,
              attributes_json=None) -> int:
    """Run model loading through ``model_command`` and calculate placement."""
    try:
        from fire_planner.cli import model_command
        captured = {}
        original = model_command.build_building_model

        def capture(*args, **kwargs):
            model = original(*args, **kwargs)
            captured["model"] = model
            return model

        model_command.build_building_model = capture
        try:
            output = __import__("io").StringIO()
            with contextlib.redirect_stdout(output):
                model_code = model_command.run_model(
                    path, review=review, metres_per_unit=metres_per_unit,
                    svg=svg, attributes_json=attributes_json,
                )
        finally:
            model_command.build_building_model = original
        lines = output.getvalue().strip().splitlines()
        base = json.loads(lines[-1]) if lines else {}
        if model_code != 0 or "model" not in captured:
            base.update({"command": "place", "status": "placement_incomplete",
                         "placement": {"selected": [], "uncovered": [], "objective": 0,
                                       "optimality": "none"},
                         "verification": {"valid": False, "issues": [
                             {"code": "MODEL_NOT_READY", "ref": "", "message": "metric model unavailable"}]},
                         "coverage": {"covered": 0, "total": 0},
                         "distance": {"entries": 0, "unreachable": 0}})
            print(json.dumps(base, sort_keys=True, ensure_ascii=False))
            return 1 if model_code == 1 else 2

        model = captured["model"]
        profile = _profile(profile_json, max_distance_m)
        candidates = sample_candidates(model, spacing_m=spacing_m)
        regions = protected_regions(model, spacing_m=spacing_m)
        matrix = build_distance_matrix(model, candidates, regions)
        coverage = coverage_matrix(matrix, regions, profile)
        greedy = greedy_cover(regions, candidates, coverage, profile.profile_id)
        try:
            solution = exhaustive_cover(regions, candidates, coverage, profile_id=profile.profile_id)
        except CadFailure:
            solution = greedy
        report = verify_placement(
            solution, regions, coverage, candidates,
            constraints={"max_mount_height_m": profile.max_mount_height_m,
                         "min_per_floor": min_per_floor},
        )
        uncovered = tuple(r for r in regions if r.region_id in solution.uncovered)
        covered = sum(coverage.covers(c.candidate_id, r.region_id)
                      for c in candidates for r in regions)
        total = len(candidates) * len(regions)
        if solution.uncovered:
            status = "placement_infeasible" if solution.optimality == "exact" else "placement_incomplete"
        elif not report.valid:
            status = "placement_incomplete"
        else:
            status = "placement_valid"
        if svg:
            _append_svg(Path(svg), path, candidates, solution.selected, uncovered)
        result = {
            "command": "place", "status": status,
            "placement": {"selected": list(solution.selected), "uncovered": list(solution.uncovered),
                          "objective": solution.objective, "optimality": solution.optimality},
            "verification": {"valid": report.valid,
                             "issues": [{"code": i.code, "ref": i.ref, "message": i.message}
                                        for i in report.issues],
                             "optimality": report.optimality},
            "coverage": {"covered": covered, "total": total, "regions": len(regions)},
            "distance": {"entries": len(matrix.entries), "unreachable": len(matrix.unreachable)},
            "diagnostics": base.get("diagnostics", []),
        }
        print(json.dumps(result, sort_keys=True, ensure_ascii=False))
        return 0 if status == "placement_valid" else 2
    except CadFailure as failure:
        print(json.dumps({"code": failure.code, "message": failure.message},
                         sort_keys=True, ensure_ascii=False), file=sys.stderr)
        return 1
