from dataclasses import dataclass
from math import isfinite

from shapely.geometry import Point, Polygon

from fire_planner.cad.diagnostics import CadFailure
from fire_planner.routing.graph import build_graph, domain_from_model
from fire_planner.routing.routes import route


@dataclass(frozen=True)
class PlacementConstraints:
    min_per_floor: int | None = None
    max_candidates: int = 2000
    max_protected: int = 2000
    max_mount_height_m: float = float("inf")
    max_distance_m: float | None = None
    normative_authorized: bool = True

    def __post_init__(self):
        for name, value in (("min_per_floor", self.min_per_floor),
                            ("max_candidates", self.max_candidates),
                            ("max_protected", self.max_protected)):
            if value is not None and (not isinstance(value, int) or isinstance(value, bool)
                                      or value < (0 if name == "min_per_floor" else 1)):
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


def verify_placement(solution, *legacy, model=None, profile=None, candidates=None, protected=None, constraints=None):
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
    if len(candidates) > constraints.max_candidates or len(protected) > constraints.max_protected:
        raise CadFailure("CONSTRAINT_INVALID", "placement resource limit exceeded")
    domain = domain_from_model(model)
    graph = build_graph(model)
    cmap = {c.candidate_id: c for c in candidates}
    issues, checked = [], []
    if len(solution.selected) != len(set(solution.selected)):
        issues.append(Issue("DUPLICATE_SELECTION", "selection", "selected candidate ids must be unique"))
    rooms = {r.room_id: r for r in model.rooms}
    for cid in solution.selected:
        c = cmap.get(cid)
        if c is None:
            issues.append(Issue("UNKNOWN_CANDIDATE", cid, "candidate id is unknown"))
            continue
        room = rooms.get(c.room_id)
        point = Point(c.point_m)
        if room is None or not Polygon(room.loop_m, room.holes_m).contains(point) or not domain.contains_point(c.point_m):
            issues.append(Issue("INADMISSIBLE_POSITION", cid, "position is outside the admissible geometry"))
        if c.mount_height_m is not None and c.mount_height_m > constraints.max_mount_height_m:
            issues.append(Issue("MOUNT_HEIGHT_EXCEEDED", cid, "mount height exceeds maximum"))
    selected = [cmap[cid] for cid in solution.selected if cid in cmap]
    for region in sorted(protected, key=lambda x: x.region_id):
        checked.append(region.region_id)
        room = rooms.get(region.room_id)
        required = region.required_classes() or (room.attributes.fire_classes if room else ())
        if not required or not set(required).issubset(profile.fire_classes):
            issues.append(Issue("CLASS_UNKNOWN", region.region_id, "required fire class is not supported"))
        covered = False
        for candidate in selected:
            if not domain.contains_point(candidate.point_m):
                continue
            lengths = [route(graph, domain, candidate.point_m, point).length_m
                       for point in region.points]
            length = min((v for v in lengths if v is not None), default=None)
            distance_limit = min(profile.max_distance_m, constraints.max_distance_m) if constraints.max_distance_m is not None else profile.max_distance_m
            if length is not None and length <= distance_limit and set(required).issubset(profile.fire_classes):
                covered = True
                break
        if not covered:
            issues.append(Issue("UNCOVERED_REGION", region.region_id, "protected region is not covered"))
    if constraints.min_per_floor is not None:
        count = sum(1 for c in selected if c.admissible and c.room_id in rooms
                    and Polygon(rooms[c.room_id].loop_m, rooms[c.room_id].holes_m).contains(Point(c.point_m)))
        if count < constraints.min_per_floor:
            issues.append(Issue("PER_FLOOR_MINIMUM", "floor", "minimum positions not met"))
    diagnostics = ("EXPERIMENTAL_PROFILE",) if profile.provenance == "experimental" else ()
    return VerificationReport(not issues, tuple(issues), tuple(checked), solution.optimality,
                              profile.provenance == "certified" and constraints.normative_authorized, diagnostics)
