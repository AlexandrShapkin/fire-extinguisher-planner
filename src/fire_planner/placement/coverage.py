from dataclasses import dataclass
from math import isfinite
from fire_planner.cad.diagnostics import CadFailure
from .candidates import CandidatePosition, ProtectedRegion
from .distance import DistanceMatrix
from fire_planner.rules.catalogue import parse_rank


@dataclass(frozen=True)
class DeviceProfile:
    profile_id: str
    device_type: str
    max_distance_m: float
    max_mount_height_m: float
    fire_classes: frozenset[str]
    rank: str
    provenance: str = "certified"

    def __post_init__(self):
        if (not isfinite(self.max_distance_m) or self.max_distance_m <= 0
                or not isfinite(self.max_mount_height_m) or self.max_mount_height_m <= 0):
            raise ValueError("profile limits must be finite and positive")
        parse_rank(self.rank)


@dataclass(frozen=True)
class Coverage:
    values: tuple[tuple[str, str, bool], ...]
    region_samples: tuple[tuple[str, tuple[str, ...]], ...] = ()

    def __post_init__(self):
        index = {}
        for candidate_id, key, value in self.values:
            previous = index.get((candidate_id, key), True)
            index[(candidate_id, key)] = previous and bool(value)
        object.__setattr__(self, "_index", index)
        object.__setattr__(self, "_region_samples", dict(self.region_samples))

    def _exact(self, candidate_id, key):
        return self._index.get((candidate_id, key), False)

    def covers(self, candidate_id, key):
        if key in self._region_samples:
            samples = self._region_samples[key]
            return bool(samples) and all(self._exact(candidate_id, sample)
                                         for sample in samples)
        if (candidate_id, key) in self._index:
            return self._index[(candidate_id, key)]
        # Compatibility for direct legacy Coverage rows keyed by region_id.
        prefix, separator, suffix = key.rpartition(":S")
        if separator and len(suffix) == 4 and suffix.isdigit():
            if (candidate_id, prefix) in self._index:
                return self._index[(candidate_id, prefix)]
        return False


def _constraint_rows(constraints):
    if constraints is None:
        return ()
    if hasattr(constraints, "kind"):
        return (constraints,)
    rows = getattr(constraints, "constraints", None)
    if rows is not None:
        return tuple(rows)
    if isinstance(constraints, (tuple, list)):
        return tuple(constraints)
    return ()


def distance_limit_m(profile, constraints=()):
    """Materialized distance limit shared by optimizer inputs and verifier."""
    limit = profile.max_distance_m
    constraint_limit = getattr(constraints, "max_distance_m", None)
    if constraint_limit is not None:
        try:
            value = float(constraint_limit)
        except (TypeError, ValueError):
            raise CadFailure("CONSTRAINT_INVALID", "distance constraint must be finite") from None
        if not isfinite(value):
            raise CadFailure("CONSTRAINT_INVALID", "distance constraint must be finite")
        limit = min(limit, value)
    for constraint in _constraint_rows(constraints):
        kind = getattr(constraint, "kind", None)
        kind_value = getattr(kind, "value", kind)
        if kind_value == "MAX_DISTANCE":
            try:
                value = float(getattr(constraint, "value"))
            except (TypeError, ValueError):
                raise CadFailure("CONSTRAINT_INVALID", "distance constraint must be finite") from None
            if not isfinite(value):
                raise CadFailure("CONSTRAINT_INVALID", "distance constraint must be finite")
            limit = min(limit, value)
    return limit


def classes_supported(region: ProtectedRegion, profile: DeviceProfile) -> bool:
    required = region.required_classes()
    return bool(required) and set(required).issubset(profile.fire_classes)


def route_distance_covered(profile: DeviceProfile, length_m: float | None,
                           distance_limit: float) -> bool:
    return (profile.max_mount_height_m >= 1.0
            and length_m is not None
            and isfinite(length_m)
            and length_m <= distance_limit)


def sample_covered(region: ProtectedRegion, profile: DeviceProfile,
                   length_m: float | None, distance_limit: float) -> bool:
    """Shared coverage predicate; the verifier still recomputes every route."""
    return (region.sampled
            and classes_supported(region, profile)
            and route_distance_covered(profile, length_m, distance_limit))


def coverage_matrix(matrix, protected, profile, constraints=()):
    regions = {region.region_id: region for region in protected}
    required = {region_id: set(region.required_sample_ids)
                for region_id, region in regions.items()}
    limit = distance_limit_m(profile, constraints)
    decided = {}
    for entry in matrix.entries:
        region = regions.get(entry.region_id)
        ok = False
        if region is not None and entry.sample_id in required[entry.region_id]:
            ok = (entry.admissible and sample_covered(region, profile, entry.length_m, limit))
        key = (entry.candidate_id, entry.sample_id)
        decided[key] = decided.get(key, True) and ok
    values = tuple((candidate_id, sample_id, value)
                   for (candidate_id, sample_id), value in sorted(decided.items()))
    region_samples = tuple(sorted(
        (region.region_id, region.required_sample_ids)
        for region in protected
    ))
    return Coverage(values, region_samples)
