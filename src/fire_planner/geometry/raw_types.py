"""Validated, source-preserving geometry values."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from enum import StrEnum
from typing import TypeAlias, Union

from fire_planner.cad.diagnostics import CadFailure, Diagnostic
from fire_planner.cad.probe import SourceFormat

Point: TypeAlias = tuple[float, float]


def _fail(field: str, reason: str) -> None:
    raise CadFailure("RAW_GEOMETRY_INVALID", f"{field}: {reason}")


def _finite(value: object, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        _fail(field, "must be a finite number")
    result = float(value)
    if not math.isfinite(result):
        _fail(field, "must be a finite number")
    return result


def _point(value: object, field: str) -> Point:
    if not isinstance(value, tuple) or len(value) != 2:
        _fail(field, "must be a 2-tuple")
    return (_finite(value[0], f"{field}[0]"), _finite(value[1], f"{field}[1]"))


def _points(values: object, field: str, minimum: int) -> tuple[Point, ...]:
    if not isinstance(values, tuple) or len(values) < minimum:
        _fail(field, f"must contain at least {minimum} points")
    return tuple(_point(item, f"{field}[{index}]") for index, item in enumerate(values))


def _provenance(value: object) -> Provenance:
    if not isinstance(value, Provenance):
        _fail("provenance", "must be a Provenance")
    return value


class Confidence(StrEnum):
    EXACT = "exact"
    DERIVED = "derived"
    APPROXIMATED = "approximated"


class ReviewState(StrEnum):
    PROPOSED = "proposed"
    CONFIRMED = "confirmed"
    REJECTED = "rejected"


@dataclass(frozen=True, slots=True)
class SourceId:
    format: SourceFormat
    sha256: str
    sheet_ref: str

    def __post_init__(self) -> None:
        if not isinstance(self.format, SourceFormat):
            _fail("format", "must be a SourceFormat")
        if not isinstance(self.sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", self.sha256):
            _fail("sha256", "must be 64 lowercase hexadecimal characters")
        if not isinstance(self.sheet_ref, str) or not self.sheet_ref:
            _fail("sheet_ref", "must be non-empty")

    def to_dict(self) -> dict[str, object]:
        return {"format": self.format.value, "sha256": self.sha256, "sheet_ref": self.sheet_ref}


@dataclass(frozen=True, slots=True)
class Transform:
    m11: float
    m12: float
    m21: float
    m22: float
    tx: float
    ty: float

    def __post_init__(self) -> None:
        for name in ("m11", "m12", "m21", "m22", "tx", "ty"):
            object.__setattr__(self, name, _finite(getattr(self, name), name))
        if self.determinant == 0:
            raise CadFailure("TRANSFORM_DEGENERATE", "Transform determinant must be non-zero")

    @property
    def determinant(self) -> float:
        return self.m11 * self.m22 - self.m12 * self.m21

    def apply(self, point: Point) -> Point:
        x, y = _point(point, "point")
        return (self.m11 * x + self.m12 * y + self.tx,
                self.m21 * x + self.m22 * y + self.ty)

    def compose(self, other: Transform) -> Transform:
        return Transform(
            self.m11 * other.m11 + self.m12 * other.m21,
            self.m11 * other.m12 + self.m12 * other.m22,
            self.m21 * other.m11 + self.m22 * other.m21,
            self.m21 * other.m12 + self.m22 * other.m22,
            self.m11 * other.tx + self.m12 * other.ty + self.tx,
            self.m21 * other.tx + self.m22 * other.ty + self.ty,
        )

    @property
    def is_reflection(self) -> bool:
        return self.determinant < 0

    @property
    def is_identity(self) -> bool:
        return self == Transform.identity()

    @property
    def rotation_deg(self) -> float:
        return math.degrees(math.atan2(self.m21, self.m11))

    @property
    def is_conformal(self) -> bool:
        c1 = (self.m11, self.m21)
        c2 = (self.m12, self.m22)
        dot = c1[0] * c2[0] + c1[1] * c2[1]
        n1 = math.hypot(*c1)
        n2 = math.hypot(*c2)
        scale = max(n1, n2, 1.0)
        return abs(dot) <= 1e-12 * scale * scale and abs(n1 - n2) <= 1e-12 * scale

    @classmethod
    def identity(cls) -> Transform:
        return cls(1, 0, 0, 1, 0, 0)

    @classmethod
    def translate(cls, dx: float, dy: float) -> Transform:
        return cls(1, 0, 0, 1, dx, dy)

    @classmethod
    def scale(cls, sx: float, sy: float) -> Transform:
        return cls(sx, 0, 0, sy, 0, 0)

    @classmethod
    def rotate(cls, deg: float) -> Transform:
        radians = math.radians(_finite(deg, "deg"))
        return cls(math.cos(radians), -math.sin(radians), math.sin(radians), math.cos(radians), 0, 0)

    def to_dict(self) -> list[float]:
        return [self.m11, self.m12, self.m21, self.m22, self.tx, self.ty]


@dataclass(frozen=True, slots=True)
class Provenance:
    """transform_chain is in application order: replay index zero first."""
    source_format: SourceFormat
    source_sha256: str
    sheet_ref: str
    entity_ref: str | None
    layer: str | None
    transform_chain: tuple[Transform, ...]
    extraction_method: str
    confidence: Confidence
    block_path: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.source_format, SourceFormat):
            _fail("source_format", "must be a SourceFormat")
        if not isinstance(self.source_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", self.source_sha256):
            _fail("source_sha256", "must be 64 lowercase hexadecimal characters")
        for name, value in (("sheet_ref", self.sheet_ref), ("extraction_method", self.extraction_method)):
            if not isinstance(value, str) or not value:
                _fail(name, "must be non-empty")
        for name, value in (("entity_ref", self.entity_ref), ("layer", self.layer)):
            if value is not None and not isinstance(value, str):
                _fail(name, "must be a string or None")
        if not isinstance(self.transform_chain, tuple) or not all(isinstance(item, Transform) for item in self.transform_chain):
            _fail("transform_chain", "must be a tuple of Transform")
        if not isinstance(self.confidence, Confidence):
            _fail("confidence", "must be a Confidence")
        if not isinstance(self.block_path, tuple) or any(not isinstance(item, str) or not item for item in self.block_path):
            _fail("block_path", "must contain non-empty strings")

    def to_dict(self) -> dict[str, object]:
        return {"source_format": self.source_format.value, "source_sha256": self.source_sha256,
                "sheet_ref": self.sheet_ref, "entity_ref": self.entity_ref, "layer": self.layer,
                "transform_chain": [item.to_dict() for item in self.transform_chain],
                "extraction_method": self.extraction_method, "confidence": self.confidence.value,
                "block_path": list(self.block_path)}


def _base_post(self: object) -> None:
    _provenance(getattr(self, "provenance"))


@dataclass(frozen=True, slots=True)
class RawSegment:
    start: Point
    end: Point
    provenance: Provenance
    def __post_init__(self) -> None:
        object.__setattr__(self, "start", _point(self.start, "start"))
        object.__setattr__(self, "end", _point(self.end, "end"))
        _base_post(self)
        if self.start == self.end:
            raise CadFailure("RAW_SEGMENT_ZERO_LENGTH", "Segment start and end must differ")
    def to_dict(self) -> dict[str, object]:
        return {"kind": "segment", "start": list(self.start), "end": list(self.end), "provenance": self.provenance.to_dict()}


@dataclass(frozen=True, slots=True)
class RawPolyline:
    """Polyline whose non-zero bulges are circular arcs, not straight lines.

    Bulges preserve exact DXF values for corresponding closing segments and
    are not silently approximated.
    """
    points: tuple[Point, ...]
    closed: bool
    provenance: Provenance
    bulges: tuple[float, ...] = ()
    def __post_init__(self) -> None:
        object.__setattr__(self, "points", _points(self.points, "points", 2))
        _base_post(self)
        if not isinstance(self.closed, bool):
            _fail("closed", "must be bool")
        if not isinstance(self.bulges, tuple) or (self.bulges and len(self.bulges) != len(self.points)):
            _fail("bulges", "must be empty or match points length")
        object.__setattr__(self, "bulges", tuple(_finite(v, "bulges") for v in self.bulges))
        if any(abs(v) > 10 for v in self.bulges):
            _fail("bulges", "absolute value must be at most 10")
    def to_dict(self) -> dict[str, object]:
        return {"kind": "polyline", "points": [list(p) for p in self.points], "closed": self.closed,
                "bulges": list(self.bulges), "provenance": self.provenance.to_dict()}


@dataclass(frozen=True, slots=True)
class RawArc:
    center: Point
    radius: float
    start_angle_deg: float
    end_angle_deg: float
    provenance: Provenance
    def __post_init__(self) -> None:
        object.__setattr__(self, "center", _point(self.center, "center"))
        object.__setattr__(self, "radius", _finite(self.radius, "radius"))
        object.__setattr__(self, "start_angle_deg", _finite(self.start_angle_deg, "start_angle_deg"))
        object.__setattr__(self, "end_angle_deg", _finite(self.end_angle_deg, "end_angle_deg"))
        _base_post(self)
        if self.radius <= 0:
            _fail("radius", "must be positive")
    def to_dict(self) -> dict[str, object]:
        return {"kind": "arc", "center": list(self.center), "radius": self.radius,
                "start_angle_deg": self.start_angle_deg, "end_angle_deg": self.end_angle_deg,
                "provenance": self.provenance.to_dict()}


@dataclass(frozen=True, slots=True)
class RawCircle:
    center: Point
    radius: float
    provenance: Provenance
    def __post_init__(self) -> None:
        object.__setattr__(self, "center", _point(self.center, "center"))
        object.__setattr__(self, "radius", _finite(self.radius, "radius"))
        _base_post(self)
        if self.radius <= 0:
            _fail("radius", "must be positive")
    def to_dict(self) -> dict[str, object]:
        return {"kind": "circle", "center": list(self.center), "radius": self.radius, "provenance": self.provenance.to_dict()}


@dataclass(frozen=True, slots=True)
class RawFlattenedCurve:
    """A curve flattened by the source parser; None means tolerance is unknown."""
    points: tuple[Point, ...]
    flattening_tolerance: float | None
    provenance: Provenance
    def __post_init__(self) -> None:
        object.__setattr__(self, "points", _points(self.points, "points", 2))
        _base_post(self)
        if self.flattening_tolerance is not None:
            object.__setattr__(self, "flattening_tolerance", _finite(self.flattening_tolerance, "flattening_tolerance"))
            if self.flattening_tolerance < 0:
                _fail("flattening_tolerance", "must be non-negative")
        elif self.provenance.confidence is Confidence.EXACT:
            raise CadFailure("RAW_GEOMETRY_INVALID", "flattening_tolerance: None cannot have EXACT confidence")
    def to_dict(self) -> dict[str, object]:
        return {"kind": "flattened_curve", "points": [list(p) for p in self.points],
                "flattening_tolerance": self.flattening_tolerance, "provenance": self.provenance.to_dict()}


@dataclass(frozen=True, slots=True)
class RawBoundaryLoop:
    points: tuple[Point, ...]
    is_outer: bool
    provenance: Provenance
    def __post_init__(self) -> None:
        object.__setattr__(self, "points", _points(self.points, "points", 3))
        _base_post(self)
        if self.points[0] != self.points[-1]:
            raise CadFailure("RAW_BOUNDARY_OPEN", "Boundary loop must be explicitly closed")
        if not isinstance(self.is_outer, bool):
            _fail("is_outer", "must be bool")
    def to_dict(self) -> dict[str, object]:
        return {"kind": "boundary_loop", "points": [list(p) for p in self.points],
                "is_outer": self.is_outer, "provenance": self.provenance.to_dict()}


def _bbox(value: object, field: str) -> tuple[float, float, float, float]:
    if not isinstance(value, tuple) or len(value) != 4:
        _fail(field, "must be a 4-tuple")
    result = tuple(_finite(item, f"{field}[{i}]") for i, item in enumerate(value))
    if result[0] > result[2] or result[1] > result[3]:
        _fail(field, "minimum must not exceed maximum")
    return (result[0], result[1], result[2], result[3])


@dataclass(frozen=True, slots=True)
class RawTextAnchor:
    """Positioned label; empty text remains a valid anchor."""
    bbox: tuple[float, float, float, float]
    text: str
    provenance: Provenance
    def __post_init__(self) -> None:
        object.__setattr__(self, "bbox", _bbox(self.bbox, "bbox"))
        _base_post(self)
        if not isinstance(self.text, str):
            _fail("text", "must be a string")
    def to_dict(self) -> dict[str, object]:
        return {"kind": "text_anchor", "bbox": list(self.bbox), "text": self.text, "provenance": self.provenance.to_dict()}


@dataclass(frozen=True, slots=True)
class RawImageRef:
    bbox: tuple[float, float, float, float]
    image_ref: str
    provenance: Provenance
    def __post_init__(self) -> None:
        object.__setattr__(self, "bbox", _bbox(self.bbox, "bbox"))
        _base_post(self)
        if not isinstance(self.image_ref, str) or not self.image_ref:
            _fail("image_ref", "must be non-empty")
    def to_dict(self) -> dict[str, object]:
        return {"kind": "image_ref", "bbox": list(self.bbox), "image_ref": self.image_ref, "provenance": self.provenance.to_dict()}


RawPrimitive: TypeAlias = Union[RawSegment, RawPolyline, RawArc, RawCircle, RawFlattenedCurve, RawBoundaryLoop, RawTextAnchor, RawImageRef]


@dataclass(frozen=True, slots=True)
class Omission:
    kind: str
    count: int
    reason: str
    def __post_init__(self) -> None:
        if not isinstance(self.kind, str) or not self.kind: _fail("kind", "must be non-empty")
        if isinstance(self.count, bool) or not isinstance(self.count, int) or self.count <= 0: _fail("count", "must be a positive integer")
        if not isinstance(self.reason, str) or not self.reason: _fail("reason", "must be non-empty")
    def to_dict(self) -> dict[str, object]:
        return {"kind": self.kind, "count": self.count, "reason": self.reason}


def primitive_kind(primitive: RawPrimitive) -> str:
    name = type(primitive).__name__.removeprefix("Raw")
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


def _first_coordinate(item: RawPrimitive) -> Point:
    if isinstance(item, (RawSegment, RawPolyline, RawFlattenedCurve, RawBoundaryLoop)): return item.points[0] if hasattr(item, "points") else item.start
    if isinstance(item, RawSegment): return item.start
    if isinstance(item, (RawArc, RawCircle)): return item.center
    return (item.bbox[0], item.bbox[1])


def bounding_box(primitive: RawPrimitive) -> tuple[float, float, float, float]:
    if isinstance(primitive, RawSegment): points = (primitive.start, primitive.end)
    elif isinstance(primitive, (RawPolyline, RawFlattenedCurve, RawBoundaryLoop)): points = primitive.points
    elif isinstance(primitive, (RawArc, RawCircle)): return (primitive.center[0] - primitive.radius, primitive.center[1] - primitive.radius, primitive.center[0] + primitive.radius, primitive.center[1] + primitive.radius)
    else: return primitive.bbox
    xs, ys = zip(*points)
    return (min(xs), min(ys), max(xs), max(ys))


@dataclass(frozen=True, slots=True)
class ExtractionResult:
    primitives: tuple[RawPrimitive, ...]
    omissions: tuple[Omission, ...]
    diagnostics: tuple[Diagnostic, ...]
    def __post_init__(self) -> None:
        if not isinstance(self.primitives, tuple) or not all(isinstance(p, (RawSegment, RawPolyline, RawArc, RawCircle, RawFlattenedCurve, RawBoundaryLoop, RawTextAnchor, RawImageRef)) for p in self.primitives):
            _fail("primitives", "must contain raw primitives")
        if not isinstance(self.omissions, tuple) or not all(isinstance(o, Omission) for o in self.omissions): _fail("omissions", "must contain Omission values")
        if not isinstance(self.diagnostics, tuple) or not all(isinstance(d, Diagnostic) for d in self.diagnostics): _fail("diagnostics", "must contain Diagnostic values")
        object.__setattr__(self, "primitives", tuple(sorted(self.primitives, key=lambda p: (p.provenance.source_sha256, p.provenance.sheet_ref, primitive_kind(p), _first_coordinate(p)))))
        object.__setattr__(self, "omissions", tuple(sorted(self.omissions, key=lambda o: (o.kind, o.reason, o.count))))
        object.__setattr__(self, "diagnostics", tuple(sorted(self.diagnostics, key=lambda d: (d.code, d.message))))
    def to_dict(self) -> dict[str, object]:
        return {"primitives": [p.to_dict() for p in self.primitives], "omissions": [o.to_dict() for o in self.omissions],
                "diagnostics": [{"code": d.code, "severity": d.severity.value, "message": d.message, "entity_refs": list(d.entity_refs)} for d in self.diagnostics]}


@dataclass(frozen=True, slots=True)
class RoomCandidate:
    loop: tuple[Point, ...]
    area_source_units: float
    provenance_refs: tuple[str, ...]
    review_state: ReviewState
    holes: tuple[tuple[Point, ...], ...] = ()
    def __post_init__(self) -> None:
        object.__setattr__(self, "loop", _points(self.loop, "loop", 3))
        object.__setattr__(self, "area_source_units", _finite(self.area_source_units, "area_source_units"))
        if self.area_source_units < 0 or not isinstance(self.provenance_refs, tuple) or not all(isinstance(x, str) for x in self.provenance_refs) or not isinstance(self.review_state, ReviewState):
            _fail("room", "invalid room fields")
        if self.loop[0] != self.loop[-1]: _fail("loop", "must be closed")
        object.__setattr__(self, "holes", tuple(_points(h, "holes", 3) for h in self.holes))
        if any(h[0] != h[-1] for h in self.holes): _fail("holes", "must be closed")

    def to_dict(self) -> dict[str, object]:
        return {"loop": [list(p) for p in self.loop], "area_source_units": self.area_source_units,
                "provenance_refs": list(self.provenance_refs), "review_state": self.review_state.value,
                "holes": [[list(p) for p in hole] for hole in self.holes]}


@dataclass(frozen=True, slots=True)
class RoomReconstructionResult:
    """Result of room reconstruction.

    Unresolved paths are open by nature and are never closed automatically.
    Only ``RoomCandidate.loop`` and ``holes`` must be closed.
    """
    rooms: tuple[RoomCandidate, ...]
    unresolved_loops: tuple[tuple[Point, ...], ...]
    diagnostics: tuple[Diagnostic, ...] = ()
    def __post_init__(self) -> None:
        if not isinstance(self.rooms, tuple) or not all(isinstance(r, RoomCandidate) for r in self.rooms): _fail("rooms", "must contain RoomCandidate values")
        object.__setattr__(
            self, "rooms",
            tuple(sorted(self.rooms, key=lambda r: (r.loop[0], r.area_source_units))),
        )
        unresolved_loops = tuple(
            _points(loop, "unresolved_loops", 2) for loop in self.unresolved_loops
        )
        object.__setattr__(
            self, "unresolved_loops",
            tuple(sorted(unresolved_loops, key=lambda loop: (loop[0], loop))),
        )
        if not isinstance(self.diagnostics, tuple) or not all(isinstance(d, Diagnostic) for d in self.diagnostics): _fail("diagnostics", "must contain Diagnostic values")

    def to_dict(self) -> dict[str, object]:
        return {"rooms": [room.to_dict() for room in self.rooms],
                "unresolved_loops": [[list(p) for p in loop] for loop in self.unresolved_loops],
                "diagnostics": [{"code": d.code, "severity": d.severity.value, "message": d.message,
                                 "entity_refs": list(d.entity_refs)} for d in self.diagnostics]}
