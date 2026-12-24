"""Immutable application of human geometry review decisions."""
from __future__ import annotations
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Any
from shapely.geometry import Polygon
from fire_planner.cad.diagnostics import CadFailure, Diagnostic, Severity
from .candidates import ProposedGeometry
from .doors import DoorCandidate
from .raw_types import RoomCandidate, ReviewState, RawSegment
from .walls import WallCandidate

class ReviewAction(StrEnum):
    CONFIRM = "confirm"
    REJECT = "reject"
    CORRECT = "correct"

@dataclass(frozen=True, slots=True)
class ReviewDecision:
    kind: str
    candidate_id: str
    action: ReviewAction
    payload: dict[str, Any] | None = None
    note: str = ""
    reviewer: str = ""
    decided_at: str = ""
    def __post_init__(self):
        if self.kind not in {"room", "wall", "door", "obstacle"} or not isinstance(self.candidate_id, str):
            raise CadFailure("REVIEW_INVALID", "invalid decision")
        if not isinstance(self.action, ReviewAction):
            raise CadFailure("REVIEW_INVALID", "invalid action")

@dataclass(frozen=True, slots=True)
class GeometryReview:
    schema: str
    source_sha256: str
    base_revision: int
    decisions: tuple[ReviewDecision, ...]

@dataclass(frozen=True, slots=True)
class ReviewedGeometry:
    rooms: tuple
    walls: tuple
    doors: tuple
    obstacles: tuple
    unresolved_loops: tuple
    rejected_ids: tuple[str, ...]
    revision: int
    source_sha256: str
    diagnostics: tuple[Diagnostic, ...]
    sheet_ref: str = ""
    # Parallel to the four reviewed groups; retained IDs must not shift on rejection.
    candidate_ids: tuple[tuple[str, ...], ...] = ((), (), (), ())
    confirmed_obstacle_ids: tuple[str, ...] = ()

def _correct_room(value, payload):
    try:
        shell = tuple(tuple(p) for p in payload["loop"])
        holes = tuple(tuple(tuple(p) for p in h) for h in payload.get("holes", value.holes))
        poly = Polygon(shell, holes)
        if shell[0] != shell[-1] or not poly.is_valid or not poly.is_simple or poly.area <= 0:
            raise ValueError
        if any(not Polygon(h).is_valid or not Polygon(shell).contains(Polygon(h)) for h in holes):
            raise ValueError
        return RoomCandidate(shell, poly.area, value.provenance_refs, ReviewState.CONFIRMED, holes)
    except (KeyError, IndexError, TypeError, ValueError, AssertionError) as exc:
        raise CadFailure("REVIEW_INVALID_CORRECTION", "room polygon is invalid") from exc

def apply_review(proposal: ProposedGeometry, review: GeometryReview) -> ReviewedGeometry:
    if not isinstance(proposal, ProposedGeometry):
        raise CadFailure("REVIEW_ALREADY_APPLIED", "A review can only be applied to a proposal")
    if review.base_revision != proposal.revision:
        raise CadFailure("REVIEW_STALE", "review base revision does not match proposal")
    if review.source_sha256 != proposal.source_sha256:
        raise CadFailure("REVIEW_SOURCE_MISMATCH", "review source does not match proposal")
    all_items = {x.candidate_id: x for group in (proposal.rooms, proposal.walls, proposal.doors, proposal.obstacles) for x in group}
    if len({d.candidate_id for d in review.decisions}) != len(review.decisions):
        raise CadFailure("REVIEW_DUPLICATE_DECISION", "candidate has more than one decision")
    decisions = sorted(review.decisions, key=lambda d: (d.kind, d.candidate_id, d.action.value))
    diagnostics = []
    chosen = {}
    for d in decisions:
        if d.candidate_id not in all_items:
            diagnostics.append(Diagnostic("CANDIDATE_UNKNOWN", Severity.WARNING, d.candidate_id, (d.candidate_id,)))
            continue
        chosen[d.candidate_id] = d
    groups = []
    group_ids = []
    confirmed_obstacles = []
    rejected = []
    for original_group in (proposal.rooms, proposal.walls, proposal.doors, proposal.obstacles):
        out = []
        ids = []
        for identified in original_group:
            decision = chosen.get(identified.candidate_id)
            value = identified.value
            if decision and decision.kind != identified.candidate_id.split(":", 1)[0]:
                raise CadFailure("REVIEW_INVALID", "kind does not match candidate")
            if decision and decision.action is ReviewAction.REJECT and not isinstance(value, DoorCandidate):
                rejected.append(identified.candidate_id)
                continue
            ids.append(identified.candidate_id)
            if decision is None:
                out.append(value)
                continue
            if decision.action is ReviewAction.REJECT:
                rejected.append(identified.candidate_id)
                if isinstance(value, DoorCandidate):
                    value = DoorCandidate(value.gap_start, value.gap_end, value.width, value.evidence, ReviewState.REJECTED, value.room_ids, value.opening_kind)
                out.append(value)
                continue
            if decision.action is ReviewAction.CORRECT:
                p = decision.payload or {}
                if identified.candidate_id.startswith("room:"): value = _correct_room(value, p)
                elif identified.candidate_id.startswith("wall:"):
                    segment = RawSegment(tuple(p["start"]), tuple(p["end"]), value.segment.provenance)
                    value = WallCandidate(segment, (segment,), value.kind, value.evidence, ReviewState.CONFIRMED)
                elif identified.candidate_id.startswith("door:"):
                    kind = p.get("opening_kind", value.opening_kind)
                    rooms = tuple(p.get("room_ids", value.room_ids))
                    value = DoorCandidate(tuple(p["gap_start"]), tuple(p["gap_end"]), float(p.get("width", value.width)), value.evidence, ReviewState.CONFIRMED, rooms, kind)
            if decision.action is ReviewAction.CONFIRM:
                if decision.kind == "obstacle":
                    confirmed_obstacles.append(identified.candidate_id)
                else:
                    value = replace(value, review_state=ReviewState.CONFIRMED)
            out.append(value)
        groups.append(tuple(out))
        group_ids.append(tuple(ids))
    return ReviewedGeometry(*groups, proposal.unresolved_loops, tuple(sorted(rejected)), review.base_revision + 1,
                             proposal.source_sha256, tuple(diagnostics), proposal.sheet_ref,
                             tuple(group_ids), tuple(confirmed_obstacles))
