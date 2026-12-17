"""End-to-end deterministic placement command."""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from dataclasses import replace
from pathlib import Path

from fire_planner.cad.diagnostics import CadFailure
from fire_planner.cad.probe import probe
from fire_planner.placement import (
    DeviceProfile, EVIDENCE_SCHEMA_VERSION, EvidenceLimits, build_distance_matrix,
    coverage_matrix, distance_limit_m, exhaustive_cover, greedy_cover,
    protected_regions, sample_candidates, verify_placement, PlacementConstraints,
)
from fire_planner.rules.constraints import (
    ConstraintKind, effective_constraints, normalize_floor_minimum,
)
from fire_planner.cli.model_pipeline import build_reviewed_model, build_manual_model, _load_attributes
from fire_planner.model.validation import validate_model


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


def _append_svg(path: Path, source: Path, candidates, selected, uncovered, routes=()) -> None:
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
    def route_lines(items):
        lines = []
        for route in items:
            for segment in route.get("checked_segments", []):
                a, b = segment[0], segment[1]
                lines.append(
                    f'<line class="checked-route" data-sample-id="{route.get("sample_id", "")}" '
                    f'x1="{float(a[0]):.6g}" y1="{float(a[1]):.6g}" '
                    f'x2="{float(b[0]):.6g}" y2="{float(b[1]):.6g}"/>'
                )
        return "".join(lines)
    cmap = {c.candidate_id: c for c in candidates}
    selected_items = ((i, cmap[i].point_m) for i in selected if i in cmap)
    uncovered_items = (
        (i, (r.required_points or r.points)[0])
        for i, r in uncovered if (r.required_points or r.points)
    )
    extra = (
        '<g id="placement-candidates">' + circles(((c.candidate_id, c.point_m) for c in candidates), "candidate") + "</g>"
        '<g id="placement-selected">' + circles(selected_items, "selected") + "</g>"
        '<g id="placement-routes">' + route_lines(routes) + "</g>"
        '<g id="placement-uncovered">' + circles(uncovered_items, "uncovered") + "</g>"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text.replace("</svg>", extra + "</svg>"), encoding="utf-8")


def normative_report_authorized(*, sampled_coverage: bool, bridge_authorized: bool,
                                constraints, rejected_constraints) -> bool:
    """Normative readiness requires more than a successful constraint bridge."""
    return (not sampled_coverage and bridge_authorized and bool(constraints)
            and not rejected_constraints
            and all(c.provenance.value == "VERIFIED_RULE" for c in constraints))


def _constraint_detail(c):
    return {
        "id": c.constraint_id, "kind": c.kind.value, "value": c.value,
        "unit": c.unit, "scope": c.scope, "source_rule_id": c.source_rule_id,
        "bundle_id": c.bundle_id, "bundle_hash": c.bundle_hash,
        "verification": c.verification.value if c.verification is not None else None,
        "provenance": c.provenance.value,
        "effective": ({"start": c.effective.start.isoformat(),
                       "end": c.effective.end.isoformat()}
                      if c.effective is not None else None),
    }


def _canonical_json(value) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False,
                      separators=(",", ":"))


def _stable_id(value) -> str:
    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _empty_evidence(profile, constraints, valid):
    constraint_limit = getattr(constraints, "max_distance_m", None)
    try:
        effective_limit = distance_limit_m(profile, constraints)
    except CadFailure:
        effective_limit = float(profile.max_distance_m)
    constraint_mount = getattr(constraints, "max_mount_height_m", None)
    constraint_mount = (float(constraint_mount)
                        if constraint_mount is not None and constraint_mount != float("inf")
                        else None)
    effective_mount = (min(constraint_mount, float(profile.max_mount_height_m))
                       if constraint_mount is not None else float(profile.max_mount_height_m))
    return {
        "schema_version": EVIDENCE_SCHEMA_VERSION,
        "verification_valid": bool(valid),
        "counts": {"regions": 0, "required_samples": 0, "covered_samples": 0,
                   "uncovered_samples": 0, "occupied_samples": 0, "missing_regions": 0,
                   "all_occupied_regions": 0},
        "limits": {
            "profile_id": profile.profile_id, "profile_device_type": profile.device_type,
            "profile_rank": profile.rank, "profile_provenance": profile.provenance,
            "profile_fire_classes": sorted(profile.fire_classes),
            "profile_max_distance_m": float(profile.max_distance_m),
            "profile_max_mount_height_m": float(profile.max_mount_height_m),
            "constraint_max_distance_m": constraint_limit,
            "constraint_max_mount_height_m": constraint_mount,
            "effective_distance_limit_m": float(effective_limit),
            "effective_max_mount_height_m": effective_mount,
            "sampled_coverage": True, "whole_area_proof": False,
            "normative_compliance": False,
        },
        "selected_devices": [], "regions": [], "critical_route": None,
        "maximum_checked_qualifying_distance_m": None,
    }


def _routes_from_evidence(evidence):
    routes = []
    for region in evidence.get("regions", []):
        for sample in region.get("samples", []):
            witness = sample.get("witness")
            if not witness:
                continue
            routes.append({
                "selected": witness["candidate_id"],
                "region": region["region_id"],
                "room_id": sample["room_id"],
                "selected_room_id": witness.get("selected_room_id"),
                "sample_id": sample["sample_id"],
                "length_m": witness["length_m"],
                "checked_segments": witness["checked_segments"],
            })
    return routes


def run_place(path: Path, *, review=None, metres_per_unit=None, profile_json=None,
              spacing_m=2.0, max_distance_m=30.0, min_per_floor=None, svg=None,
              attributes_json=None, constraints=(), trace=None, trace_review=None,
              page=None, layout=None, evidence_limits=None) -> int:
    """Run model loading through ``model_command`` and calculate placement."""
    try:
        started = time.perf_counter()
        try:
            validated_min = (None if min_per_floor is None
                             else normalize_floor_minimum(min_per_floor))
            effective = effective_constraints(constraints, explicit_min=validated_min)
        except ValueError as exc:
            raise CadFailure("CONSTRAINT_INVALID", "placement constraints are invalid") from exc
        rejected_constraints = effective.rejected
        bridge_authorized = effective.normative_authorized
        if any(code in rejected_constraints for code in (
                "CONSTRAINT_INVALID", "CONSTRAINT_UNIT_UNSUPPORTED",
                "CONSTRAINT_UNSUPPORTED_KIND", "CONSTRAINT_SCOPE_UNRESOLVED")):
            raise CadFailure("CONSTRAINT_INVALID", "placement constraints are invalid")
        if "CONSTRAINT_CONFLICT" in rejected_constraints:
            print(json.dumps({
                "code": "CONSTRAINT_CONFLICT",
                "message": "placement constraints conflict",
                "provenance": "EXPLICIT_CLI",
                "value": min_per_floor,
                "rejected": [_constraint_detail(c)
                             for c in effective.rejected_contributors],
            }, sort_keys=True, ensure_ascii=False), file=sys.stderr)
            return 1
        # A sampled placement verifier is never itself a normative proof.
        effective = replace(effective, normative_authorized=False)
        constraints = effective
        if (trace is None) != (trace_review is None):
            raise CadFailure("MANUAL_TRACE_ARGUMENTS_INCOMPLETE", "trace and trace-review must be supplied together")
        manual_metadata = None
        if trace is not None:
            if review is not None or metres_per_unit is not None:
                raise CadFailure("MANUAL_TRACE_ARGUMENTS_CONFLICT", "manual trace supplies review and scale")
            model, manual_metadata, manual_scale = build_manual_model(
                trace, trace_review, attributes=attributes_json, source_path=path,
                page=page, layout=layout)
        else:
            model = build_reviewed_model(path, review=review, metres_per_unit=metres_per_unit,
                                         attributes=attributes_json)
        validation = validate_model(model) if manual_metadata else None
        if validation is not None and not (validation.geometry_ready and validation.routing_ready):
            raise CadFailure("MANUAL_TRACE_GEOMETRY_BLOCKED", "validated geometry or topology is not ready")
        base = {"diagnostics": []}
        profile = _profile(profile_json, max_distance_m)
        candidates = sample_candidates(model, spacing_m=spacing_m)
        regions = protected_regions(model, spacing_m=spacing_m)
        matrix = build_distance_matrix(model, candidates, regions)
        effective_min = effective.min_per_floor
        coverage = coverage_matrix(matrix, regions, profile, constraints=constraints)
        greedy = greedy_cover(regions, candidates, coverage, profile.profile_id, effective_min,
                              constraints=constraints)
        try:
            solution = exhaustive_cover(regions, candidates, coverage, profile_id=profile.profile_id,
                                        constraints=constraints, min_per_floor=effective_min)
        except CadFailure:
            solution = greedy
        evidence_limits = evidence_limits or EvidenceLimits()
        report = verify_placement(solution, model=model, profile=profile,
            candidates=candidates, protected=regions,
            # The same immutable effective set is consumed by optimization and
            # verification; sampled coverage still prevents normative proof.
            constraints=effective, evidence_limits=evidence_limits,
        )
        if solution.uncovered:
            status = "placement_infeasible" if solution.optimality == "exact" else "placement_incomplete"
        elif not report.valid:
            status = "placement_incomplete"
        else:
            status = "placement_valid"
        uncovered = tuple(r for r in regions if r.region_id in solution.uncovered)
        evidence = report.evidence
        if evidence is None:
            if candidates or regions or solution.selected:
                raise CadFailure("EVIDENCE_MISSING", "independent verifier evidence is required")
            evidence = _empty_evidence(profile, effective, report.valid)
        else:
            evidence = dict(evidence)
        verified_count = sum(c.provenance.value == "VERIFIED_RULE" for c in constraints)
        experimental_count = sum(c.provenance.value == "EXPERIMENTAL" for c in constraints)
        # Sampled candidate coverage is never a normative placement proof.
        normative_authorized = normative_report_authorized(
            sampled_coverage=True, bridge_authorized=bridge_authorized,
            constraints=constraints, rejected_constraints=rejected_constraints)
        rule_metadata = None
        if constraints:
            first = constraints[0]
            rule_metadata = {
                "bundle_id": first.bundle_id,
                "bundle_hash": first.bundle_hash,
                "verification": first.verification.value if first.verification is not None else None,
                "scope": first.scope,
                "bridge_authorized": bridge_authorized,
                "as_of": (effective.as_of.isoformat()
                          if effective.as_of is not None else None),
                "effective": (_constraint_detail(first)["effective"]
                              if first.effective is not None else None),
            }
        constraint_details = [_constraint_detail(c) for c in constraints]
        contributor_details = [_constraint_detail(c) for c in effective.contributors]
        selected_positions = []
        cmap = {c.candidate_id: c for c in candidates}
        for cid in solution.selected:
            if cid in cmap:
                selected_positions.append({"candidate_id": cid, "x": cmap[cid].point_m[0],
                                           "y": cmap[cid].point_m[1], "room_id": cmap[cid].room_id})
        routes = _routes_from_evidence(evidence)
        source_info = ({"sha256": manual_metadata["source"]["sha256"], "format": "manual-trace",
                        "sheet": manual_metadata["source"].get("page") and f"page:{manual_metadata['source']['page']}" or manual_metadata["source"].get("layout"),
                        "trace_sha256": manual_metadata["trace_sha256"],
                        "bbox": manual_metadata["source"].get("bbox")}
                       if manual_metadata else
                       {"sha256": probe(path).fingerprint.sha256, "size_bytes": probe(path).fingerprint.size_bytes,
                        "format": probe(path).format.value, "sheet": "Model"})
        profile_identity = {
            "profile_id": profile.profile_id, "device_type": profile.device_type,
            "provenance": profile.provenance, "fire_classes": sorted(profile.fire_classes),
            "max_distance_m": float(profile.max_distance_m),
            "max_mount_height_m": float(profile.max_mount_height_m), "rank": profile.rank,
        }
        parameters = {"spacing": spacing_m, "margin": 0.3, "max_distance": max_distance_m,
                      "min_per_floor": min_per_floor, "max_primitives": 2000}
        evidence_body = {key: value for key, value in evidence.items() if key != "evidence_id"}
        evidence_id = _stable_id({
            "model_revision": model.revision,
            "source": source_info,
            "profile": profile_identity,
            "parameters": {"spacing": spacing_m, "margin": 0.3,
                           "max_distance": max_distance_m, "min_per_floor": min_per_floor},
            "evidence": evidence_body,
        })
        evidence["evidence_id"] = evidence_id
        evidence["verification_valid"] = bool(report.valid)
        counts = evidence.get("counts", {})
        report_data = {
            "schema_version": "research-report-v1", "model_revision": model.revision,
            "source": source_info,
            "scale": {"metres_per_unit": (manual_scale.metres_per_unit if manual_metadata else metres_per_unit),
                      "state": "CONFIRMED" if (manual_metadata or metres_per_unit is not None) else "REQUIRED"},
            "attributes_applied": len(model.rooms),
            "rules": rule_metadata,
            "profile": {"profile_id": profile.profile_id, "device_type": profile.device_type,
                        "mode": "normative" if normative_authorized else "experimental"},
            "profiles": [{"profile_id": profile.profile_id, "device_type": profile.device_type,
                          "provenance": profile.provenance, "fire_classes": sorted(profile.fire_classes),
                          "max_distance_m": profile.max_distance_m, "max_mount_height_m": profile.max_mount_height_m}],
            "constraints": {"applied": constraint_details,
                            "contributors": contributor_details,
                            "verified": [c.constraint_id for c in constraints if c.provenance.value == "VERIFIED_RULE"],
                            "experimental": [c.constraint_id for c in constraints if c.provenance.value == "EXPERIMENTAL"],
                            "rejected": list(rejected_constraints),
                            "deduplicated": list(effective.deduplicated)},
            "placement": {"selected": selected_positions, "uncovered": list(solution.uncovered),
                          "objective": solution.objective, "optimality": solution.optimality},
            "routes": routes,
            "evidence": evidence,
            "verification": {"valid": report.valid, "issues": [{"code": i.code, "ref": i.ref, "message": i.message} for i in report.issues]},
            "runtime_s": time.perf_counter() - started,
            "parameters": parameters,
            "limitations": ["sampled coverage only", "experimental placement validity",
                            "no normative compliance unless authorized", "intra-room detours are visibility-based",
                            "no whole-area proof"],
            "sampled_coverage": True, "experimental_placement": not normative_authorized,
            "normative_compliance": False,
        }
        report_core = {key: value for key, value in report_data.items()
                       if key not in ("runtime_s", "report_id")}
        report_id = _stable_id(report_core)
        report_data["report_id"] = report_id
        result = {
            "command": "place", "status": status,
            "report_id": report_id, "evidence_id": evidence_id,
            "placement": {"selected": list(solution.selected), "uncovered": list(solution.uncovered),
                          "objective": solution.objective, "optimality": solution.optimality},
            "verification": {"valid": report.valid,
                             "issues": [{"code": i.code, "ref": i.ref, "message": i.message}
                                        for i in report.issues],
                             "optimality": report.optimality,
                             "compliance_authorized": report.compliance_authorized,
                             "diagnostics": list(report.diagnostics)},
            "coverage": {"covered": counts.get("covered_samples", 0),
                         "total": counts.get("required_samples", 0),
                         "regions": counts.get("regions", len(regions)),
                         "required": counts.get("required_samples", 0),
                         "uncovered": counts.get("uncovered_samples", 0),
                         "occupied": counts.get("occupied_samples", 0)},
            "distance": {"entries": len(matrix.entries), "unreachable": len(matrix.unreachable),
                         "maximum_checked_qualifying_distance_m": evidence.get("maximum_checked_qualifying_distance_m"),
                         "critical_route_length_m": (evidence.get("critical_route") or {}).get("length_m")},
            "constraints": {"applied": constraint_details,
                            "contributors": contributor_details,
                            "verified_count": verified_count,
                            "experimental_count": experimental_count,
                            "rejected": list(rejected_constraints),
                            "deduplicated": list(effective.deduplicated),
                            "normative_authorized": normative_authorized,
                            "bridge_authorized": bridge_authorized},
            "diagnostics": base.get("diagnostics", []),
            "report": report_data,
        }
        encoded_result = json.dumps(result, sort_keys=True, ensure_ascii=False)
        if len(encoded_result.encode("utf-8")) > evidence_limits.max_output_bytes:
            raise CadFailure("EVIDENCE_LIMIT", "report output limit exceeded")
        if svg:
            _append_svg(Path(svg), path, candidates, solution.selected, uncovered, routes=routes)
        print(encoded_result)
        return 0 if status == "placement_valid" else 2
    except CadFailure as failure:
        print(json.dumps({"code": failure.code, "message": failure.message},
                         sort_keys=True, ensure_ascii=False), file=sys.stderr)
        return 1
