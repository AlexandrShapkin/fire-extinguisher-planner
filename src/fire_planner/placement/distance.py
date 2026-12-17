from dataclasses import dataclass
from fire_planner.cad.diagnostics import CadFailure
from fire_planner.routing.graph import build_graph, domain_from_model
from fire_planner.routing.routes import route
from .candidates import CandidatePosition, ProtectedRegion, SampleLimits


@dataclass(frozen=True)
class DistanceEntry:
    candidate_id: str
    region_id: str
    length_m: float | None
    sample_id: str = ""
    admissible: bool = True

    def __post_init__(self):
        if not self.sample_id:
            object.__setattr__(self, "sample_id", f"{self.region_id}:S0000")


@dataclass(frozen=True)
class DistanceMatrix:
    entries: tuple[DistanceEntry, ...]
    unreachable: tuple[tuple[str, str], ...]

    @property
    def unreachable_samples(self) -> tuple[tuple[str, str], ...]:
        return tuple(sorted({
            (entry.candidate_id, entry.sample_id)
            for entry in self.entries if entry.length_m is None
        }))


def build_distance_matrix(model, candidates, protected, *, limits: SampleLimits | None = None):
    """Route every candidate to every required sample independently.

    Occupied/blocked samples are intentionally excluded by their explicit
    status; required samples never collapse to a region-level minimum.
    """
    limits = limits or SampleLimits()
    if len(candidates) > limits.max_candidates:
        raise CadFailure("SAMPLING_LIMIT", "candidate sampling limit exceeded")
    if len(protected) > limits.max_regions:
        raise CadFailure("SAMPLING_LIMIT", "protected region sampling limit exceeded")
    required_total = sum(len(region.required_samples) for region in protected)
    if required_total > limits.max_samples:
        raise CadFailure("SAMPLING_LIMIT", "protected sample sampling limit exceeded")
    if len(candidates) * required_total > limits.max_expansion:
        raise CadFailure("SAMPLING_LIMIT", "sample x candidate expansion limit exceeded")
    graph = build_graph(model)
    domain = domain_from_model(model)
    entries = []
    for candidate in sorted(candidates, key=lambda item: item.candidate_id):
        for region in sorted(protected, key=lambda item: item.region_id):
            for sample_id, point in sorted(region.required_samples, key=lambda item: item[0]):
                result = route(graph, domain, candidate.point_m, point)
                entries.append(DistanceEntry(candidate.candidate_id, region.region_id,
                                             result.length_m, sample_id, candidate.admissible))
    out = tuple(sorted(entries, key=lambda entry: (entry.candidate_id, entry.region_id,
                                                   entry.sample_id)))
    unreachable = tuple(sorted({
        (entry.candidate_id, entry.region_id)
        for entry in out if entry.length_m is None
    }))
    return DistanceMatrix(out, unreachable)
