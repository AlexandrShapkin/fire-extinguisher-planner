"""Geometric, reviewable classification of proposed door gaps."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Mapping, Sequence

from fire_planner.cad.diagnostics import CadFailure
from .doors import DoorCandidate
from .raw_types import RawArc, RawFlattenedCurve, RawPolyline, RawSegment, RawPrimitive, ReviewState, bounding_box


class DoorKind(StrEnum):
    DOOR = "door"
    OPENING = "opening"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class DoorEvidence:
    gap: DoorCandidate
    kind: DoorKind
    evidence: tuple[str, ...]
    review_state: ReviewState


def _distance_to_box(point, box):
    return math.hypot(max(box[0] - point[0], 0, point[0] - box[2]),
                      max(box[1] - point[1], 0, point[1] - box[3]))


def classify_door_candidates(
    gaps: Sequence[DoorCandidate], primitives: Sequence[RawPrimitive], *,
    layer_hints: Mapping[str, str] | None = None,
    swing_radius_tolerance: float = 0.1,
) -> tuple[DoorEvidence, ...]:
    if not math.isfinite(swing_radius_tolerance) or swing_radius_tolerance < 0:
        raise CadFailure("DOOR_SEMANTICS_INVALID", "tolerance must be finite and non-negative")
    if layer_hints is not None:
        for value in layer_hints.values():
            if not isinstance(value, str):
                raise CadFailure("DOOR_SEMANTICS_INVALID", "layer hint values must be strings")
    result = []
    for gap in gaps:
        tolerance = swing_radius_tolerance * gap.width
        evidence = set(gap.evidence)
        evidence.update(item for item in gap.evidence if item.startswith("entity:"))
        arc = leaf = False
        name_hint = window_hint = False
        for primitive in primitives:
            names = tuple(primitive.provenance.block_path) + ((primitive.provenance.layer,) if primitive.provenance.layer else ())
            if any(re.search("door|двер", name, re.I) for name in names):
                name_hint = True
            if any(re.search("window|окно|glazing|витраж", name, re.I) for name in names):
                window_hint = True
            if layer_hints and primitive.provenance.layer:
                for pattern, value in layer_hints.items():
                    if re.match(pattern, primitive.provenance.layer) and re.search(
                            "window|окно|glazing|витраж", value, re.I):
                        window_hint = True
            box = bounding_box(primitive)
            near = min(_distance_to_box(gap.gap_start, box), _distance_to_box(gap.gap_end, box)) <= tolerance
            if near and isinstance(primitive, (RawArc, RawFlattenedCurve)):
                arc = True
            if isinstance(primitive, (RawSegment, RawPolyline)):
                points = (primitive.start, primitive.end) if isinstance(primitive, RawSegment) else (primitive.points[0], primitive.points[-1])
                if min(math.dist(point, endpoint) for point in points for endpoint in (gap.gap_start, gap.gap_end)) <= tolerance:
                    leaf = True
        if name_hint:
            evidence.add("name_hint")
        if arc:
            evidence.add("swing_arc")
        if leaf:
            evidence.add("leaf_segment")
        if window_hint:
            evidence.add("window_hint")
        kind = DoorKind.DOOR if arc or leaf else DoorKind.OPENING if window_hint else DoorKind.UNKNOWN
        result.append(DoorEvidence(gap, kind, tuple(sorted(evidence)), ReviewState.PROPOSED))
    return tuple(sorted(result, key=lambda item: (item.gap.gap_start, item.gap.gap_end, item.gap.width)))
