from dataclasses import dataclass
from math import isfinite

from shapely.geometry import Point, Polygon

from fire_planner.cad.diagnostics import CadFailure
from fire_planner.routing.graph import build_graph, domain_from_model
from fire_planner.routing.routes import route
from .coverage import distance_limit_m, route_distance_covered

EVIDENCE_SCHEMA_VERSION = "coverage-evidence-v1"


@dataclass(frozen=True)
class EvidenceLimits:
    max_samples: int = 2000
    max_segments: int = 20_000
    max_output_bytes: int = 4_000_000

    def __post_init__(self):
        for name in ("max_samples", "max_segments", "max_output_bytes"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise CadFailure("EVIDENCE_LIMIT", f"{name} must be a finite nonnegative integer")


@dataclass(frozen=True)
class PlacementConstraints:
    min_per_floor: int | None = None
    max_candidates: int = 2000
    max_protected: int = 2000
    max_mount_height_m: float = float("inf")
    max_distance_m: float | None = None
    normative_authorized: bool = True
    max_samples: int = 2000
    max_expansion: int = 50_000

    def __post_init__(self):
        for name in ("min_per_floor", "max_candidates", "max_protected",
                     "max_samples", "max_expansion"):
            value = getattr(self, name)
            if value is None:
                continue
            lower = 0 if name in ("min_per_floor", "max_samples", "max_expansion") else 1
            if (isinstance(value, bool) or not isinstance(value, int) or value < lower):
                raise CadFailure("CONSTRAINT_INVALID", f"{name} must be a finite nonnegative integer")
        if not isfinite(self.max_mount_height_m) or self.max_mount_height_m <= 0:
            raise CadFailure("CONSTRAINT_INVALID", "max_mount_height_m must be finite and positive")
        if self.max_distance_m is not None and (not isfinite(self.max_distance_m) or self.max_distance_m <= 0):
            raise CadFailure("CONSTRAINT_INVALID", "max_distance_m must be finite and positive")


@dataclass(frozen=True)
class Issue:
    code: str
    ref: str
    message: str


@dataclass(frozen=True)
class VerificationReport:
    valid: bool
    issues: tuple[Issue, ...]
    checked: tuple[str, ...]
    optimality: str = ""
    compliance_authorized: bool = True
    diagnostics: tuple[str, ...] = ()
    evidence: dict | None = None


def _finite_or_none(value):
    if value is None:
        return None
    number = float(value)
    return number if isfinite(number) else None


def _segments(checked_segments):
    return [[[float(a[0]), float(a[1])], [float(b[0]), float(b[1])], float(length)]
            for a, b, length in checked_segments]


def _occupied_evidence(region):
    return [
        {"sample_id": sample_id, "region_id": region.region_id, "room_id": region.room_id,
         "x": float(point[0]), "y": float(point[1]), "status": "occupied"}
        for sample_id, point in sorted(region.occupied_samples, key=lambda item: item[0])
    ]


def _region_evidence(region, samples, *, covered_count, required_count,
                     missing_evidence, no_walkable_samples):
    occupied = _occupied_evidence(region)
    return {
        "region_id": region.region_id,
        "room_id": region.room_id,
        "sampled": bool(region.sampled),
        "sampling_state": region.sampling_state,
        "required_count": required_count,
        "covered_count": covered_count,
        "uncovered_count": required_count - covered_count,
        "occupied_count": len(occupied),
        "missing_evidence": bool(missing_evidence),
        "no_walkable_samples": bool(no_walkable_samples),
        "samples": samples,
        "occupied_samples": occupied,
    }


def _selected_device_evidence(solution, cmap, eligible, profile, distance_limit, device_max):
    selected_devices = []
    for cid in sorted(set(solution.selected)):
        candidate = cmap.get(cid)
        if candidate is None:
            selected_devices.append({
                "candidate_id": cid, "room_id": None, "x": None, "y": None,
                "admissible": False, "verified_eligible": False,
                "constraints": [], "mount_height_m": None,
                "profile_id": profile.profile_id, "device_type": profile.device_type,
                "rank": profile.rank, "provenance": profile.provenance,
                "fire_classes": sorted(profile.fire_classes),
                "max_distance_m": float(profile.max_distance_m),
                "max_mount_height_m": float(profile.max_mount_height_m),
                "effective_distance_limit_m": float(distance_limit),
                "max_checked_qualifying_distance_m": device_max.get(cid),
            })
            continue
        selected_devices.append({
            "candidate_id": cid,
            "room_id": candidate.room_id,
            "x": float(candidate.point_m[0]),
            "y": float(candidate.point_m[1]),
            "admissible": bool(candidate.admissible),
            "verified_eligible": cid in eligible,
            "constraints": list(candidate.constraints),
            "mount_height_m": _finite_or_none(candidate.mount_height_m),
            "profile_id": profile.profile_id,
            "device_type": profile.device_type,
            "rank": profile.rank,
            "provenance": profile.provenance,
            "fire_classes": sorted(profile.fire_classes),
            "max_distance_m": float(profile.max_distance_m),
            "max_mount_height_m": float(profile.max_mount_height_m),
            "effective_distance_limit_m": float(distance_limit),
            "max_checked_qualifying_distance_m": device_max.get(cid),
        })
    return selected_devices


def _finalize_evidence(*, profile, constraints, distance_limit, eligible, solution,
                       cmap, region_evidence, witness_routes, issues, limits,
                       segment_count):
    critical_route = None
    maximum_checked = None
    if witness_routes:
        critical = min(witness_routes, key=lambda item: (
            -item["length_m"], item["sample_id"], item["candidate_id"], item["region_id"]))
        critical_route = {
            "sample_id": critical["sample_id"],
            "region_id": critical["region_id"],
            "room_id": critical["room_id"],
            "candidate_id": critical["candidate_id"],
            "selected_room_id": critical["selected_room_id"],
            "length_m": critical["length_m"],
            "checked_segments": critical["checked_segments"],
        }
        maximum_checked = critical["length_m"]
        if segment_count + len(critical["checked_segments"]) > limits.max_segments:
            raise CadFailure("EVIDENCE_LIMIT", "evidence segment limit exceeded")
    device_max = {}
    for route_entry in witness_routes:
        cid = route_entry["candidate_id"]
        current = device_max.get(cid)
        if current is None or route_entry["length_m"] > current:
            device_max[cid] = route_entry["length_m"]
    counts = {
        "regions": len(region_evidence),
        "required_samples": sum(region["required_count"] for region in region_evidence),
        "covered_samples": sum(region["covered_count"] for region in region_evidence),
        "uncovered_samples": sum(region["uncovered_count"] for region in region_evidence),
        "occupied_samples": sum(region["occupied_count"] for region in region_evidence),
        "missing_regions": sum(bool(region["missing_evidence"]) for region in region_evidence),
        "all_occupied_regions": sum(bool(region["no_walkable_samples"])
                                    for region in region_evidence),
    }
    constraint_limit = constraints.max_distance_m if constraints.max_distance_m is not None else None
    constraint_mount = _finite_or_none(constraints.max_mount_height_m)
    effective_mount = (min(constraint_mount, float(profile.max_mount_height_m))
                       if constraint_mount is not None else float(profile.max_mount_height_m))
    limits_payload = {
        "profile_id": profile.profile_id,
        "profile_device_type": profile.device_type,
        "profile_rank": profile.rank,
        "profile_provenance": profile.provenance,
        "profile_fire_classes": sorted(profile.fire_classes),
        "profile_max_distance_m": float(profile.max_distance_m),
        "profile_max_mount_height_m": float(profile.max_mount_height_m),
        "constraint_max_distance_m": constraint_limit,
        "constraint_max_mount_height_m": constraint_mount,
        "effective_distance_limit_m": float(distance_limit),
        "effective_max_mount_height_m": effective_mount,
        "sampled_coverage": True,
        "whole_area_proof": False,
        "normative_compliance": False,
    }
    return {
        "schema_version": EVIDENCE_SCHEMA_VERSION,
        "verification_valid": not issues,
        "counts": counts,
        "limits": limits_payload,
        "selected_devices": _selected_device_evidence(
            solution, cmap, eligible, profile, distance_limit, device_max),
        "regions": region_evidence,
        "critical_route": critical_route,
        "maximum_checked_qualifying_distance_m": maximum_checked,
    }


def verify_placement(solution, *legacy, model=None, profile=None, candidates=None,
                     protected=None, constraints=None, evidence_limits=None):
    # Compatibility for the pre-independent API is intentionally isolated;
    # the production path below never consumes a coverage matrix.
    if legacy:
        old_protected, _coverage, old_candidates = legacy[:3]
        old_constraints = constraints or {}
        issues = []
        cmap = {c.candidate_id: c for c in old_candidates}
        if any(c.mount_height_m is not None and c.mount_height_m > old_constraints.get("max_mount_height_m", float("inf"))
               for c in (cmap.get(i) for i in solution.selected) if c):
            issues.append(Issue("MOUNT_HEIGHT_EXCEEDED", "selection", "mount height exceeds maximum"))
        for cid in solution.selected:
            c = cmap.get(cid)
            if c is None or not c.admissible:
                issues.append(Issue("INADMISSIBLE_POSITION", cid, "position is inadmissible"))
        for region in old_protected:
            if not any(_coverage.covers(cid, region.region_id) for cid in solution.selected):
                issues.append(Issue("UNCOVERED_REGION", region.region_id, "protected region is not covered"))
        return VerificationReport(not issues, tuple(issues),
                                  tuple(r.region_id for r in old_protected), solution.optimality)
    if model is None or profile is None or candidates is None or protected is None:
        raise TypeError("model, profile, candidates, protected and constraints are required")
    if evidence_limits is None:
        evidence_limits = EvidenceLimits()
    if not isinstance(evidence_limits, EvidenceLimits):
        raise TypeError("evidence_limits must be EvidenceLimits")
    if constraints is None:
        constraints = PlacementConstraints()
    elif not isinstance(constraints, PlacementConstraints) and hasattr(constraints, "min_per_floor"):
        constraints = PlacementConstraints(
            min_per_floor=constraints.min_per_floor,
            max_mount_height_m=profile.max_mount_height_m,
            max_distance_m=constraints.max_distance_m,
            normative_authorized=constraints.normative_authorized,
        )
    elif not isinstance(constraints, PlacementConstraints):
        constraints = PlacementConstraints(**constraints)
    required_total = sum(len(region.required_samples) for region in protected)
    if len(candidates) > constraints.max_candidates or len(protected) > constraints.max_protected:
        raise CadFailure("CONSTRAINT_INVALID", "placement resource limit exceeded")
    if required_total > constraints.max_samples:
        raise CadFailure("CONSTRAINT_INVALID", "placement sample limit exceeded")
    if len(candidates) * required_total > constraints.max_expansion:
        raise CadFailure("CONSTRAINT_INVALID", "sample x candidate expansion limit exceeded")
    if sum(len(region.points) for region in protected) > evidence_limits.max_samples:
        raise CadFailure("EVIDENCE_LIMIT", "evidence sample limit exceeded")
    domain = domain_from_model(model)
    graph = build_graph(model)
    cmap = {c.candidate_id: c for c in candidates}
    issues, checked = [], []
    if len(solution.selected) != len(set(solution.selected)):
        issues.append(Issue("DUPLICATE_SELECTION", "selection", "selected candidate ids must be unique"))
    rooms = {r.room_id: r for r in model.rooms}
    distance_limit = distance_limit_m(profile, constraints)
    eligible = {}
    for cid in sorted(set(solution.selected)):
        c = cmap.get(cid)
        if c is None:
            issues.append(Issue("UNKNOWN_CANDIDATE", cid, "candidate id is unknown"))
            continue
        room = rooms.get(c.room_id)
        point = Point(c.point_m)
        admissible = bool(c.admissible)
        if (not c.admissible or room is None or not Polygon(room.loop_m, room.holes_m).contains(point)
                or not domain.contains_point(c.point_m)):
            issues.append(Issue("INADMISSIBLE_POSITION", cid, "position is outside the admissible geometry"))
            admissible = False
        if c.mount_height_m is not None and (
                c.mount_height_m > constraints.max_mount_height_m
                or c.mount_height_m > profile.max_mount_height_m):
            issues.append(Issue("MOUNT_HEIGHT_EXCEEDED", cid, "mount height exceeds maximum"))
            admissible = False
        if admissible:
            eligible[cid] = c
    region_evidence = []
    witness_routes = []
    segment_count = 0
    for region in sorted(protected, key=lambda x: x.region_id):
        checked.append(region.region_id)
        room = rooms.get(region.room_id)
        required = region.required_classes() or (room.attributes.fire_classes if room else ())
        classes_ok = bool(required) and set(required).issubset(profile.fire_classes)
        if not classes_ok:
            issues.append(Issue("CLASS_UNKNOWN", region.region_id, "required fire class is not supported"))
        if not region.sampled or not region.points:
            issues.append(Issue("REGION_SAMPLING_MISSING", region.region_id,
                                "protected region has no sampled evidence"))
            samples = [
                {"sample_id": sample_id, "region_id": region.region_id,
                 "room_id": region.room_id, "x": float(point[0]), "y": float(point[1]),
                 "status": "uncovered", "witness": None,
                 "uncovered_reason": "MISSING_EVIDENCE",
                 "closest_checked_length_m": None}
                for sample_id, point in sorted(region.required_samples, key=lambda item: item[0])
            ]
            region_evidence.append(_region_evidence(
                region, samples, covered_count=0, required_count=len(samples),
                missing_evidence=True, no_walkable_samples=False))
            continue
        if not region.required_samples:
            issues.append(Issue("NO_WALKABLE_SAMPLES", region.region_id,
                                "sampled protected points are occupied/blocked; no walkable sample obligations"))
            region_evidence.append(_region_evidence(
                region, [], covered_count=0, required_count=0,
                missing_evidence=False, no_walkable_samples=True))
            continue
        samples = []
        covered_count = 0
        for sample_id, sample_point in sorted(region.required_samples, key=lambda item: item[0]):
            witness = None
            closest = None
            saw_over_limit = False
            saw_inapplicable = False
            if classes_ok:
                for cid in sorted(eligible):
                    candidate = eligible[cid]
                    result = route(graph, domain, candidate.point_m, sample_point)
                    if result.reachable and result.length_m is not None and isfinite(result.length_m):
                        length = float(result.length_m)
                        if closest is None or length < closest:
                            closest = length
                        if route_distance_covered(profile, result.length_m, distance_limit):
                            segments = _segments(result.checked_segments)
                            segment_count += len(segments)
                            if segment_count > evidence_limits.max_segments:
                                raise CadFailure("EVIDENCE_LIMIT", "evidence segment limit exceeded")
                            witness = {
                                "candidate_id": cid,
                                "selected_room_id": candidate.room_id,
                                "length_m": length,
                                "checked_segments": segments,
                            }
                            witness_routes.append({
                                "sample_id": sample_id,
                                "region_id": region.region_id,
                                "room_id": region.room_id,
                                "candidate_id": cid,
                                "selected_room_id": candidate.room_id,
                                "length_m": length,
                                "checked_segments": segments,
                            })
                            break
                        if length > distance_limit:
                            saw_over_limit = True
                        else:
                            saw_inapplicable = True
            if witness is not None:
                covered_count += 1
                samples.append({
                    "sample_id": sample_id,
                    "region_id": region.region_id,
                    "room_id": region.room_id,
                    "x": float(sample_point[0]),
                    "y": float(sample_point[1]),
                    "status": "covered",
                    "witness": witness,
                    "uncovered_reason": None,
                    "closest_checked_length_m": None,
                })
            else:
                issues.append(Issue("UNCOVERED_REGION", sample_id,
                                    f"required sample {sample_id} is not covered by any selected admissible device"))
                if not eligible:
                    reason = "INADMISSIBILITY" if solution.selected else "UNREACHABLE"
                elif not classes_ok:
                    reason = "INADMISSIBILITY"
                elif saw_over_limit:
                    reason = "OVER_LIMIT"
                elif saw_inapplicable:
                    reason = "INADMISSIBILITY"
                elif closest is not None:
                    reason = "OVER_LIMIT"
                else:
                    reason = "UNREACHABLE"
                samples.append({
                    "sample_id": sample_id,
                    "region_id": region.region_id,
                    "room_id": region.room_id,
                    "x": float(sample_point[0]),
                    "y": float(sample_point[1]),
                    "status": "uncovered",
                    "witness": None,
                    "uncovered_reason": reason,
                    "closest_checked_length_m": closest,
                })
        region_evidence.append(_region_evidence(
            region, samples, covered_count=covered_count,
            required_count=len(region.required_samples),
            missing_evidence=False, no_walkable_samples=False))
    if constraints.min_per_floor is not None:
        count = sum(
            1 for c in eligible.values()
            if c.room_id in rooms
            and Polygon(rooms[c.room_id].loop_m, rooms[c.room_id].holes_m).contains(Point(c.point_m))
        )
        if count < constraints.min_per_floor:
            issues.append(Issue("PER_FLOOR_MINIMUM", "floor", "minimum positions not met"))
    diagnostics = ("EXPERIMENTAL_PROFILE",) if profile.provenance == "experimental" else ()
    evidence = _finalize_evidence(
        profile=profile, constraints=constraints, distance_limit=distance_limit,
        eligible=eligible, solution=solution, cmap=cmap,
        region_evidence=region_evidence, witness_routes=witness_routes,
        issues=issues, limits=evidence_limits, segment_count=segment_count)
    return VerificationReport(not issues, tuple(issues), tuple(checked), solution.optimality,
                              profile.provenance == "certified" and constraints.normative_authorized,
                              diagnostics, evidence)
