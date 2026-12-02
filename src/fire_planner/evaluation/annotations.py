"""Strict, source-linked annotation format and deterministic scoring."""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from shapely.geometry import LineString, Polygon

from fire_planner.cad.diagnostics import CadFailure
from fire_planner.geometry.raw_types import Point


def _invalid(message: str) -> None:
    raise CadFailure("ANNOTATION_INVALID", message)


def _point(value: object) -> Point:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        _invalid("point must contain two numbers")
    try:
        result = (float(value[0]), float(value[1]))
    except (TypeError, ValueError):
        _invalid("point must contain two numbers")
    if not all(math.isfinite(x) for x in result):
        _invalid("point must be finite")
    return result


def _line(value: object) -> tuple[Point, Point]:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        _invalid("segment must contain two points")
    return (_point(value[0]), _point(value[1]))


def _loop(value: object) -> tuple[Point, ...]:
    if not isinstance(value, (list, tuple)) or len(value) < 4:
        _invalid("room loop must contain at least four points")
    points = tuple(_point(item) for item in value)
    if points[0] != points[-1]:
        _invalid("room loops must be closed")
    if Polygon(points).is_empty or not Polygon(points).is_valid:
        _invalid("room loop must be a valid polygon")
    return points


@dataclass(frozen=True)
class AnnotationRegion:
    schema_version: str
    region_id: str
    source_sha256: str
    page_or_layout: str
    bbox: tuple[float, float, float, float]
    reviewed: bool
    reviewer: str | None
    walls: tuple[tuple[Point, Point], ...]
    doors: tuple[tuple[Point, Point], ...]
    rooms: tuple[tuple[Point, ...], ...]
    note: str | None = None

    def __post_init__(self) -> None:
        if self.schema_version != "annotation-v1" or not self.region_id or not self.page_or_layout:
            _invalid("invalid schema or identifiers")
        if not isinstance(self.source_sha256, str) or len(self.source_sha256) != 64:
            _invalid("source_sha256 must be a SHA-256")
        if len(self.bbox) != 4 or not all(math.isfinite(float(x)) for x in self.bbox):
            _invalid("bbox must be finite")
        if self.bbox[0] >= self.bbox[2] or self.bbox[1] >= self.bbox[3]:
            _invalid("bbox minimum must be less than maximum")
        if self.reviewed and not self.reviewer:
            _invalid("reviewed annotations require reviewer")
        if not isinstance(self.reviewed, bool):
            _invalid("reviewed must be boolean")
        for segment in (*self.walls, *self.doors):
            _line(segment)
        for room in self.rooms:
            _loop(room)

    def to_dict(self) -> dict[str, object]:
        result = {"schema_version": self.schema_version, "region_id": self.region_id,
                  "source_sha256": self.source_sha256, "page_or_layout": self.page_or_layout,
                  "bbox": list(self.bbox), "reviewed": self.reviewed, "reviewer": self.reviewer,
                  "walls": [[list(a), list(b)] for a, b in self.walls],
                  "doors": [[list(a), list(b)] for a, b in self.doors],
                  "rooms": [[list(p) for p in room] for room in self.rooms]}
        if self.note is not None:
            result["note"] = self.note
        return result


def _from_dict(data: object) -> AnnotationRegion:
    if not isinstance(data, dict):
        _invalid("annotation must be an object")
    required = {"schema_version", "region_id", "source_sha256", "page_or_layout", "bbox",
                "reviewed", "reviewer", "walls", "doors", "rooms"}
    if set(data) - required - {"note"} or not required <= set(data):
        _invalid("annotation keys are invalid")
    try:
        return AnnotationRegion(data["schema_version"], data["region_id"], data["source_sha256"],
            data["page_or_layout"], tuple(data["bbox"]), data["reviewed"], data["reviewer"],
            tuple(tuple(_line(x)) for x in data["walls"]), tuple(tuple(_line(x)) for x in data["doors"]),
            tuple(tuple(_point(p) for p in room) for room in data["rooms"]), data.get("note"))
    except CadFailure:
        raise
    except (TypeError, ValueError, KeyError) as exc:
        raise CadFailure("ANNOTATION_INVALID", "invalid annotation values") from exc


def load_annotation(path: str | Path) -> AnnotationRegion:
    try:
        with Path(path).open(encoding="utf-8") as stream:
            data = json.load(stream)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise CadFailure("ANNOTATION_INVALID", "invalid JSON annotation") from exc
    return _from_dict(data)


def dump_annotation(annotation: AnnotationRegion, path: str | Path) -> None:
    if not isinstance(annotation, AnnotationRegion):
        _invalid("expected AnnotationRegion")
    try:
        Path(path).write_text(json.dumps(annotation.to_dict(), sort_keys=True, indent=2) + "\n", encoding="utf-8")
    except OSError as exc:
        raise CadFailure("ANNOTATION_INVALID", "cannot write annotation") from exc


@dataclass(frozen=True)
class AnnotationScore:
    precision: float | None
    recall: float | None
    f1: float | None
    matched: int | None
    false_positives: int | None
    false_negatives: int | None
    mean_matching_error: float | None
    geometric_error_iou: float | None
    status: str


def _matches(proposed: Iterable, reviewed: Iterable, tolerance: float, distance):
    pairs = []
    for i, a in enumerate(proposed):
        for j, b in enumerate(reviewed):
            value = distance(a, b)
            if value <= tolerance:
                pairs.append((value, i, j))
    used_a, used_b, result = set(), set(), []
    for value, i, j in sorted(pairs):
        if i not in used_a and j not in used_b:
            used_a.add(i); used_b.add(j); result.append((value, i, j))
    return result


def score_annotations(proposed: AnnotationRegion, reviewed: AnnotationRegion, *,
                      wall_tolerance: float, door_tolerance: float,
                      room_iou_threshold: float) -> AnnotationScore:
    if not isinstance(proposed, AnnotationRegion) or not isinstance(reviewed, AnnotationRegion):
        _invalid("expected annotations")
    if not reviewed.reviewed:
        return AnnotationScore(None, None, None, None, None, None, None, None, "NOT_RUN")
    wall = _matches(proposed.walls, reviewed.walls, wall_tolerance,
                    lambda a, b: LineString(a).hausdorff_distance(LineString(b)))
    door = _matches(proposed.doors, reviewed.doors, door_tolerance,
                    lambda a, b: LineString(a).hausdorff_distance(LineString(b)))
    room = _matches(proposed.rooms, reviewed.rooms, 1.0,
                    lambda a, b: -(Polygon(a).intersection(Polygon(b)).area /
                                    Polygon(a).union(Polygon(b)).area)
                    if Polygon(a).union(Polygon(b)).area else 0.0)
    room = [(abs(value), i, j) for value, i, j in room if -value >= room_iou_threshold]
    matched = len(wall) + len(door) + len(room)
    total_p, total_r = len(proposed.walls) + len(proposed.doors) + len(proposed.rooms), len(reviewed.walls) + len(reviewed.doors) + len(reviewed.rooms)
    fp, fn = total_p - matched, total_r - matched
    precision, recall = matched / total_p if total_p else 1.0, matched / total_r if total_r else 1.0
    return AnnotationScore(precision, recall, 2 * precision * recall / (precision + recall) if precision + recall else 0.0,
        matched, fp, fn, sum(x[0] for x in wall) / len(wall) if wall else 0.0,
        sum(-x[0] for x in room) / len(room) if room else 0.0, "OK")
