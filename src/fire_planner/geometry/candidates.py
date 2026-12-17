"""Stable, reviewable geometry candidates."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from fire_planner.cad.diagnostics import CadFailure
from .doors import DoorCandidate
from .raw_types import Point, RawBoundaryLoop, RoomCandidate
from .walls import WallCandidate

_KINDS = {"room", "wall", "door", "obstacle"}


def _bad(message: str) -> None:
    raise CadFailure("CANDIDATE_INVALID", message)


def candidate_id(kind: str, source_sha256: str, sheet_ref: str, index: int) -> str:
    if kind not in _KINDS:
        _bad("kind must be room, wall, door or obstacle")
    if not isinstance(source_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", source_sha256):
        _bad("source_sha256 must be 64 lowercase hexadecimal characters")
    if not isinstance(sheet_ref, str):
        _bad("sheet_ref must be a string")
    if isinstance(index, bool) or not isinstance(index, int) or index < 0:
        _bad("index must be a non-negative integer")
    sheet = re.sub(r"[^0-9A-Za-z_-]+", "_", sheet_ref)[:32] or "sheet"
    return f"{kind}:{source_sha256[:12]}:{sheet}:{index}"


@dataclass(frozen=True, slots=True)
class IdentifiedRoom:
    candidate_id: str
    value: RoomCandidate
    def __post_init__(self) -> None:
        if not self.candidate_id.startswith("room:") or not isinstance(self.value, RoomCandidate):
            _bad("invalid room candidate")


@dataclass(frozen=True, slots=True)
class IdentifiedWall:
    candidate_id: str
    value: WallCandidate
    def __post_init__(self) -> None:
        if not self.candidate_id.startswith("wall:") or not isinstance(self.value, WallCandidate):
            _bad("invalid wall candidate")


@dataclass(frozen=True, slots=True)
class IdentifiedDoor:
    candidate_id: str
    value: DoorCandidate
    def __post_init__(self) -> None:
        if not self.candidate_id.startswith("door:") or not isinstance(self.value, DoorCandidate):
            _bad("invalid door candidate")


@dataclass(frozen=True, slots=True)
class IdentifiedObstacle:
    candidate_id: str
    value: Any
    def __post_init__(self) -> None:
        if not self.candidate_id.startswith("obstacle:"):
            _bad("invalid obstacle candidate")


@dataclass(frozen=True, slots=True)
class ObstacleCandidate:
    """Explicit polygon obstacle in source-native coordinates (closed loop)."""
    loop: tuple[Point, ...]
    provenance_refs: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        from math import isfinite
        loop = tuple(tuple(p) for p in self.loop)
        if (len(loop) < 4 or loop[0] != loop[-1] or
                any(len(p) != 2 or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not isfinite(v) for v in p)
                    for p in loop)):
            _bad("obstacle loop must be a finite closed polygon")
        object.__setattr__(self, "loop", loop)
        object.__setattr__(self, "provenance_refs", tuple(self.provenance_refs))

    @property
    def bbox(self) -> tuple[float, float, float, float]:
        xs, ys = zip(*self.loop)
        return min(xs), min(ys), max(xs), max(ys)

    def to_dict(self):
        return {"loop": [[float(x), float(y)] for x, y in self.loop],
                "bbox": list(self.bbox), "provenance_refs": list(self.provenance_refs)}


def _loop_key(value: RoomCandidate):
    return value.loop


def _wall_key(value: WallCandidate):
    return (value.kind, *sorted((value.segment.start, value.segment.end)))


def _door_key(value: DoorCandidate):
    return (value.gap_start, value.gap_end)


def _obstacle_key(value: Any):
    if hasattr(value, "loop"):
        return (0, tuple(value.bbox), tuple(value.loop))
    bbox = getattr(value, "bbox", value)
    return (1, tuple(bbox), ())


@dataclass(frozen=True, slots=True)
class ProposedGeometry:
    rooms: tuple[IdentifiedRoom, ...]
    walls: tuple[IdentifiedWall, ...]
    doors: tuple[IdentifiedDoor, ...]
    obstacles: tuple[IdentifiedObstacle, ...]
    unresolved_loops: tuple[tuple[Point, ...], ...]
    source_sha256: str
    sheet_ref: str
    revision: int = 0

    def __post_init__(self) -> None:
        if not all(isinstance(v, tuple) for v in (self.rooms, self.walls, self.doors, self.obstacles, self.unresolved_loops)):
            _bad("candidate collections must be tuples")
        values = (*self.rooms, *self.walls, *self.doors, *self.obstacles)
        if not all(isinstance(v, (IdentifiedRoom, IdentifiedWall, IdentifiedDoor, IdentifiedObstacle)) for v in values):
            _bad("invalid identified candidate")
        ids = [v.candidate_id for v in values]
        if len(ids) != len(set(ids)):
            _bad("candidate ids must be unique")
        if isinstance(self.revision, bool) or not isinstance(self.revision, int) or self.revision < 0:
            _bad("revision must be non-negative")
        if not re.fullmatch(r"[0-9a-f]{64}", self.source_sha256):
            _bad("source_sha256 must be 64 lowercase hexadecimal characters")
        for loop in self.unresolved_loops:
            if not isinstance(loop, tuple) or len(loop) < 2 or not all(isinstance(p, tuple) and len(p) == 2 for p in loop):
                _bad("unresolved loops must contain point tuples")

    def to_dict(self) -> dict[str, object]:
        return {
            "rooms": [{"candidate_id": x.candidate_id, "value": x.value.to_dict()} for x in self.rooms],
            "walls": [{"candidate_id": x.candidate_id, "value": x.value.segment.to_dict()} for x in self.walls],
            "doors": [{"candidate_id": x.candidate_id, "value": {"gap_start": list(x.value.gap_start), "gap_end": list(x.value.gap_end), "width": x.value.width}} for x in self.doors],
            "obstacles": [{"candidate_id": x.candidate_id, "value": x.value.to_dict() if hasattr(x.value, "to_dict") else x.value} for x in self.obstacles],
            "unresolved_loops": [[list(p) for p in loop] for loop in self.unresolved_loops],
            "source_sha256": self.source_sha256, "sheet_ref": self.sheet_ref, "revision": self.revision,
        }


def identify_proposal(*, rooms, walls, doors, obstacles, unresolved_loops, source_sha256, sheet_ref):
    return ProposedGeometry(
        tuple(IdentifiedRoom(candidate_id("room", source_sha256, sheet_ref, i), v) for i, v in enumerate(sorted(rooms, key=_loop_key))),
        tuple(IdentifiedWall(candidate_id("wall", source_sha256, sheet_ref, i), v) for i, v in enumerate(sorted(walls, key=_wall_key))),
        tuple(IdentifiedDoor(candidate_id("door", source_sha256, sheet_ref, i), v) for i, v in enumerate(sorted(doors, key=_door_key))),
        tuple(IdentifiedObstacle(candidate_id("obstacle", source_sha256, sheet_ref, i), v) for i, v in enumerate(sorted(obstacles, key=_obstacle_key))),
        tuple(tuple(p for p in loop) for loop in unresolved_loops), source_sha256, sheet_ref,
    )


def obstacle_candidates(primitives):
    """Return filled boundary loops as obstacles, never as walls.

    A hatch/fill is only geometric obstacle evidence; semantic classification
    and human review are required before it can affect a metric model.
    """
    return tuple(
        ObstacleCandidate(
            tuple(p.points),
            (p.provenance.entity_ref,) if p.provenance.entity_ref else (),
        )
        for p in primitives if isinstance(p, RawBoundaryLoop)
    )
