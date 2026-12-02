"""Propose straight walls, never flattening bulges, arcs, circles or curves.

Text and images supply no wall geometry. Layer names are evidence only.
All tolerances and coordinates are in the source frame, not metres.
Invalid parameters are typed operational failures, not ``ValueError``.
"""
import math
from dataclasses import dataclass
from itertools import pairwise

from .raw_types import Point, RawBoundaryLoop, RawPolyline, RawSegment, ReviewState
from fire_planner.cad.diagnostics import CadFailure


@dataclass(frozen=True, slots=True)
class WallCandidate:
    segment: RawSegment
    spans: tuple[RawSegment, ...]
    kind: str
    evidence: tuple[str, ...]
    review_state: ReviewState

    def __post_init__(self):
        if self.kind not in {"line", "filled"}:
            raise CadFailure("WALL_KIND_INVALID", "invalid wall kind")


def source_frame(p):
    return p.source_format, p.source_sha256, p.sheet_ref


def _edges(primitives):
    for p in primitives:
        if isinstance(p, RawSegment):
            yield "line", p
        elif isinstance(p, (RawPolyline, RawBoundaryLoop)):
            poly = isinstance(p, RawPolyline)
            points = p.points + (p.points[:1] if poly and p.closed else ())
            for i, (a, b) in enumerate(pairwise(points)):
                if a != b and not (poly and p.bulges and p.bulges[i]):
                    yield "line" if poly else "filled", RawSegment(a, b, p.provenance)


class Axis:
    """Local longitudinal and perpendicular coordinates about a fixed seed."""
    def __init__(self, segment):
        self.origin, end = sorted((segment.start, segment.end))
        dx, dy = end[0]-self.origin[0], end[1]-self.origin[1]
        self.length = math.hypot(dx, dy)
        self.x, self.y = dx/self.length, dy/self.length

    def coordinates(self, p):
        dx, dy = p[0]-self.origin[0], p[1]-self.origin[1]
        return dx*self.x + dy*self.y, dy*self.x - dx*self.y

    def point(self, t) -> Point:
        return self.origin[0]+t*self.x, self.origin[1]+t*self.y


def _wall_group(seed, pending, max_gap, angle):
    axis = Axis(seed)
    lo, hi = 0., axis.length
    group = [seed]
    # Keep the direction fixed: successive merges cannot walk around a bend.
    while True:
        remaining = []
        for s in pending:
            (a, h), (b, k) = sorted(map(axis.coordinates, (s.start, s.end)))
            if (max(abs(h), abs(k)) <= 1e-9 * max(1., axis.length)
                    and math.atan2(abs(k-h), b-a) <= angle
                    and max(a-hi, lo-b) <= max_gap):
                group.append(s)
                lo, hi = min(lo, a), max(hi, b)
            else:
                remaining.append(s)
        if len(remaining) == len(pending):
            break
        pending = remaining
    start, end = sorted((seed.start, seed.end))
    # Preserve the original endpoints where projection is unnecessary.
    segment = RawSegment(start if lo == 0 else axis.point(lo),
                         end if hi == axis.length else axis.point(hi), seed.provenance)
    return group, segment, remaining


def wall_candidates(primitives, *, min_length: float, max_gap: float,
                    angle_tolerance_deg: float) -> tuple[WallCandidate, ...]:
    if not all(math.isfinite(x) and x >= 0 for x in (min_length, max_gap)):
        raise CadFailure("WALL_PARAMETER_INVALID", "length and gap must be finite and non-negative")
    if not 0 < angle_tolerance_deg < 90:
        raise CadFailure("WALL_PARAMETER_INVALID", "angle tolerance must be between 0 and 90 degrees")
    buckets = {}
    for kind, segment in _edges(primitives):
        if math.dist(segment.start, segment.end) >= min_length:
            buckets.setdefault((source_frame(segment.provenance), kind), []).append(segment)
    walls = []
    for (_, kind), segments in sorted(buckets.items()):
        pending = sorted(segments, key=lambda s: (*sorted((s.start, s.end)), repr(s.provenance)))
        while pending:
            group, segment, pending = _wall_group(pending[0], pending[1:], max_gap, math.radians(angle_tolerance_deg))
            refs = {s.provenance.entity_ref for s in group if s.provenance.entity_ref}
            layers = {f"layer:{s.provenance.layer}" for s in group if s.provenance.layer}
            evidence = {f"entity:{ref}" for ref in refs} | layers | {
                f"entities:{len({s.provenance for s in group})}",
                f"max_gap:{max_gap}", f"angle_tolerance_deg:{angle_tolerance_deg}"}
            walls.append(WallCandidate(segment, tuple(group), kind, tuple(sorted(evidence)), ReviewState.PROPOSED))
    return tuple(sorted(walls, key=lambda w: (w.kind, w.segment.start, w.segment.end)))


def entity_refs(wall):
    refs = {e.removeprefix("entity:") for e in wall.evidence if e.startswith("entity:")}
    if ref := wall.segment.provenance.entity_ref:
        refs.add(ref)
    return refs
