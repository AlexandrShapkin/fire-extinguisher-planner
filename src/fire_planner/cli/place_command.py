"""End-to-end deterministic placement command."""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

from fire_planner.cad.diagnostics import CadFailure
from fire_planner.cad.probe import probe
from fire_planner.placement import (
    DeviceProfile, build_distance_matrix, coverage_matrix, exhaustive_cover,
    greedy_cover, protected_regions, sample_candidates, verify_placement, PlacementConstraints,
)
from fire_planner.cli.model_pipeline import build_reviewed_model


def _profile(path: Path | None, max_distance: float) -> DeviceProfile:
    data = {"fire_classes": ("A", "B", "C", "D", "E", "F"), "provenance": "certified"} if path is None else {}
    if path is not None:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise CadFailure("PROFILE_INVALID", "profile JSON cannot be read") from exc
    if isinstance(data, list):
        data = data[0] if data else {}
    if not isinstance(data, dict):
        raise CadFailure("PROFILE_INVALID", "profile JSON must contain an object")
    if "fire_classes" not in data or "provenance" not in data:
        raise CadFailure("PROFILE_UNSPECIFIED", "profile must explicitly specify fire_classes and provenance")
    classes = data["fire_classes"]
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
            str(data["provenance"]),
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
              attributes_json=None, constraints=()) -> int:
    """Run model loading through ``model_command`` and calculate placement."""
    try:
        started = time.perf_counter()
        rejected_constraints = tuple(getattr(constraints, "rejected", ()))
        constraints = tuple(getattr(constraints, "constraints", constraints))
        model = build_reviewed_model(path, review=review, metres_per_unit=metres_per_unit,
                                     attributes=attributes_json)
        base = {"diagnostics": []}
        profile = _profile(profile_json, max_distance_m)
        candidates = sample_candidates(model, spacing_m=spacing_m)
        regions = protected_regions(model, spacing_m=spacing_m)
        matrix = build_distance_matrix(model, candidates, regions)
        coverage = coverage_matrix(matrix, regions, profile)
        greedy = greedy_cover(regions, candidates, coverage, profile.profile_id, min_per_floor,
                              constraints=constraints)
        try:
            solution = exhaustive_cover(regions, candidates, coverage, profile_id=profile.profile_id)
        except CadFailure:
            solution = greedy
        report = verify_placement(solution, model=model, profile=profile,
            candidates=candidates, protected=regions,
            constraints=PlacementConstraints(
                min_per_floor=min_per_floor,
                max_mount_height_m=profile.max_mount_height_m,
                normative_authorized=(not constraints or all(
                    c.provenance.value == "VERIFIED_RULE" for c in constraints))),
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
        verified_count = sum(c.provenance.value == "VERIFIED_RULE" for c in constraints)
        experimental_count = sum(c.provenance.value == "EXPERIMENTAL" for c in constraints)
        normative_authorized = not constraints or verified_count == len(constraints)
        selected_positions = []
        cmap = {c.candidate_id: c for c in candidates}
        for cid in solution.selected:
            if cid in cmap:
                selected_positions.append({"candidate_id": cid, "x": cmap[cid].point_m[0],
                                           "y": cmap[cid].point_m[1], "room_id": cmap[cid].room_id})
        routes = []
        graph = __import__("fire_planner.routing.graph", fromlist=["build_graph", "domain_from_model"])
        route_api = __import__("fire_planner.routing.routes", fromlist=["route"])
        g, domain = graph.build_graph(model), graph.domain_from_model(model)
        for cid in solution.selected:
            candidate = cmap.get(cid)
            if candidate is None:
                continue
            for region in regions:
                if region.room_id != candidate.room_id:
                    continue
                paths = [route_api.route(g, domain, candidate.point_m, point) for point in region.points]
                chosen = min((p for p in paths if p.reachable), key=lambda p: p.length_m, default=None)
                if chosen is not None:
                    routes.append({"selected": cid, "region": region.region_id,
                                   "checked_segments": [[list(a), list(b), length] for a, b, length in chosen.checked_segments]})
        report_data = {
            "schema_version": "research-report-v1", "model_revision": model.revision,
            "source": {"sha256": probe(path).fingerprint.sha256, "size_bytes": probe(path).fingerprint.size_bytes,
                       "format": probe(path).format.value, "sheet": "Model"},
            "scale": {"metres_per_unit": metres_per_unit, "state": "CONFIRMED" if metres_per_unit is not None else "REQUIRED"},
            "attributes_applied": len(model.rooms),
            "rules": {"bundle_id": "candidate", "bundle_hash": "", "verification": "candidate",
                      "verification_state": "candidate", "normative_authorized": False},
            "profiles": [{"profile_id": profile.profile_id, "device_type": profile.device_type,
                          "provenance": profile.provenance, "fire_classes": sorted(profile.fire_classes),
                          "max_distance_m": profile.max_distance_m, "max_mount_height_m": profile.max_mount_height_m}],
            "constraints": {"applied": [c.constraint_id for c in constraints],
                            "verified": [c.constraint_id for c in constraints if c.provenance.value == "VERIFIED_RULE"],
                            "experimental": [c.constraint_id for c in constraints if c.provenance.value == "EXPERIMENTAL"],
                            "rejected": list(rejected_constraints)},
            "placement": {"selected": selected_positions, "uncovered": list(solution.uncovered),
                          "objective": solution.objective, "optimality": solution.optimality},
            "routes": routes,
            "verification": {"valid": report.valid, "issues": [{"code": i.code, "ref": i.ref, "message": i.message} for i in report.issues]},
            "runtime_s": time.perf_counter() - started,
            "parameters": {"spacing": spacing_m, "margin": 0.3, "max_distance": max_distance_m,
                           "min_per_floor": min_per_floor, "max_primitives": 2000},
            "limitations": ["sampled coverage only", "experimental placement validity",
                            "no normative compliance unless authorized", "intra-room detours are visibility-based",
                            "no whole-area proof"],
            "sampled_coverage": True, "experimental_placement": True, "normative_compliance": False,
        }
        result = {
            "command": "place", "status": status,
            "placement": {"selected": list(solution.selected), "uncovered": list(solution.uncovered),
                          "objective": solution.objective, "optimality": solution.optimality},
            "verification": {"valid": report.valid,
                             "issues": [{"code": i.code, "ref": i.ref, "message": i.message}
                                        for i in report.issues],
                             "optimality": report.optimality,
                             "compliance_authorized": report.compliance_authorized,
                             "diagnostics": list(report.diagnostics)},
            "coverage": {"covered": covered, "total": total, "regions": len(regions)},
            "distance": {"entries": len(matrix.entries), "unreachable": len(matrix.unreachable)},
            "constraints": {"applied": [c.constraint_id for c in constraints],
                            "verified_count": verified_count,
                            "experimental_count": experimental_count,
                            "rejected": list(rejected_constraints),
                            "normative_authorized": normative_authorized},
            "diagnostics": base.get("diagnostics", []),
            "report": report_data,
        }
        print(json.dumps(result, sort_keys=True, ensure_ascii=False))
        return 0 if status == "placement_valid" else 2
    except CadFailure as failure:
        print(json.dumps({"code": failure.code, "message": failure.message},
                         sort_keys=True, ensure_ascii=False), file=sys.stderr)
        return 1
