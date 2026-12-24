"""Propose gaps in straight walls; block hints alone never create or confirm doors.
Invalid parameters are typed operational failures, not ``ValueError``.
"""
import math
import re
from dataclasses import dataclass

from .raw_types import Point, ReviewState
from fire_planner.cad.diagnostics import CadFailure
from .openings import OPENING_KINDS
from .walls import Axis, source_frame


@dataclass(frozen=True, slots=True)
class DoorCandidate:
    gap_start: Point
    gap_end: Point
    width: float
    evidence: tuple[str, ...]
    review_state: ReviewState
    room_ids: tuple[str, ...] = ()
    opening_kind: str = "internal"

    def __post_init__(self):
        if not math.isfinite(self.width) or self.width <= 0:
            raise CadFailure("DOOR_WIDTH_INVALID", "door width must be positive and finite")
        if self.opening_kind not in OPENING_KINDS:
            raise CadFailure("DOOR_KIND_INVALID", "unknown opening kind")
        if self.opening_kind == "external_exit":
            if len(self.room_ids) > 1 or any(not isinstance(r, str) or not r for r in self.room_ids):
                raise CadFailure("DOOR_KIND_INVALID", "external exit identifies at most one room")
        elif len(self.room_ids) not in (0, 2) or len(set(self.room_ids)) != len(self.room_ids):
            raise CadFailure("DOOR_KIND_INVALID", "internal opening identifies two distinct rooms")

    @property
    def traversable(self) -> bool:
        """Only an explicitly confirmed door can participate in topology."""
        return self.review_state is ReviewState.CONFIRMED


def door_candidates(walls, primitives, *, min_width: float, max_width: float) -> tuple[DoorCandidate, ...]:
    if not (0 < min_width <= max_width and math.isfinite(max_width)):
        raise CadFailure("DOOR_PARAMETER_INVALID", "expected finite 0 < min_width <= max_width")
    hints = {}
    for p in primitives:
        names = hints.setdefault(source_frame(p.provenance), set())
        names.update("block_hint:"+n for n in p.provenance.block_path if re.search("door|двер", n, re.I))
    by_frame = {}
    for w in walls:
        if w.kind == "line":
            for span in w.spans:
                by_frame.setdefault(source_frame(span.provenance), []).append(span)
    result = []
    for frame, lines in sorted(by_frame.items()):
        gaps = {}
        for left in lines:
            axis = Axis(left)
            start = max(left.start, left.end)
            tip = axis.coordinates(start)[0]
            following = []
            for right in lines:
                if right is left:
                    continue
                s = right
                ((a, h), facing), ((b, k), _) = sorted((axis.coordinates(p), p) for p in (s.start, s.end))
                length = math.dist(s.start, s.end)
                if abs(k-h) > 1e-6*length or max(abs(h), abs(k)) > 1e-6*min(length, axis.length):
                    continue
                if a <= tip < b:
                    break  # This endpoint is covered, so cannot face a gap.
                if a > tip:
                    following.append((a, facing, right))
            else:
                if not following:
                    continue
                nearest = min(item[0] for item in following)
                width = nearest-tip
                for a, end, right in following:
                    if a == nearest and left.provenance.entity_ref and right.provenance.entity_ref:
                        ev = gaps.setdefault((start, end, width), set())
                        ev.update(f"entity:{ref}" for ref in (left.provenance.entity_ref, right.provenance.entity_ref))
        for (start, end, width), ev in gaps.items():
            ev.update(hints.get(frame, ()))
            state = ReviewState.PROPOSED
            if not min_width <= width <= max_width:
                state = ReviewState.REJECTED
                ev.add("out_of_range")
            result.append(DoorCandidate(start, end, width, tuple(sorted(ev)), state))
    return tuple(sorted(result, key=lambda d: (d.gap_start, d.gap_end, d.width)))
