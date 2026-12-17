"""Deterministic sampled placement candidates and protected regions."""
from dataclasses import dataclass
from math import ceil, isfinite
from shapely.geometry import Point, Polygon
from fire_planner.model.building import BuildingModel
from fire_planner.cad.diagnostics import CadFailure

SAMPLE_REQUIRED = "required"
SAMPLE_OCCUPIED = "occupied"
DEFAULT_MAX_SAMPLES = 2000
DEFAULT_MAX_EXPANSION = 50_000


@dataclass(frozen=True)
class CandidatePosition:
    candidate_id: str
    point_m: tuple[float, float]
    room_id: str
    admissible: bool
    constraints: tuple[str, ...] = ()
    evidence: tuple[str, ...] = ()
    mount_height_m: float | None = None


@dataclass(frozen=True)
class ProtectedRegion:
    region_id: str
    room_id: str
    points: tuple[tuple[float, float], ...]
    sampled: bool = True
    fire_class: str | None = None
    fire_classes: tuple[str, ...] = ()
    sample_ids: tuple[str, ...] = ()
    sample_statuses: tuple[str, ...] = ()

    def __post_init__(self):
        points = tuple(self.points)
        ids = tuple(self.sample_ids) or tuple(
            f"{self.region_id}:S{index:04d}" for index in range(len(points)))
        statuses = tuple(self.sample_statuses) or tuple(
            SAMPLE_REQUIRED for _ in points)
        if len(ids) != len(points) or len(set(ids)) != len(ids):
            raise ValueError("ProtectedRegion sample_ids must be unique and align with points")
        if len(statuses) != len(points) or any(
                status not in (SAMPLE_REQUIRED, SAMPLE_OCCUPIED) for status in statuses):
            raise ValueError("ProtectedRegion sample_statuses must align with points")
        object.__setattr__(self, "points", points)
        object.__setattr__(self, "sample_ids", ids)
        object.__setattr__(self, "sample_statuses", statuses)

    def required_classes(self) -> tuple[str, ...]:
        return self.fire_classes or ((self.fire_class,) if self.fire_class else ())

    @property
    def required_sample_ids(self) -> tuple[str, ...]:
        return tuple(sample_id for sample_id, status in zip(self.sample_ids, self.sample_statuses)
                     if status == SAMPLE_REQUIRED)

    @property
    def required_points(self) -> tuple[tuple[float, float], ...]:
        return tuple(point for point, status in zip(self.points, self.sample_statuses)
                     if status == SAMPLE_REQUIRED)

    @property
    def required_samples(self) -> tuple[tuple[str, tuple[float, float]], ...]:
        return tuple((sample_id, point)
                     for sample_id, point, status in zip(
                         self.sample_ids, self.points, self.sample_statuses)
                     if status == SAMPLE_REQUIRED)

    @property
    def occupied_points(self) -> tuple[tuple[float, float], ...]:
        return tuple(point for point, status in zip(self.points, self.sample_statuses)
                     if status == SAMPLE_OCCUPIED)

    @property
    def occupied_samples(self) -> tuple[tuple[str, tuple[float, float]], ...]:
        return tuple((sample_id, point)
                     for sample_id, point, status in zip(
                         self.sample_ids, self.points, self.sample_statuses)
                     if status == SAMPLE_OCCUPIED)

    @property
    def sampling_state(self) -> str:
        """Explicitly distinguish missing evidence from blocked/occupied samples."""
        if not self.sampled or not self.points:
            return "missing"
        required = sum(status == SAMPLE_REQUIRED for status in self.sample_statuses)
        if required == 0:
            return "all_occupied"
        if required < len(self.points):
            return "partial_occupied"
        return "sampled"


@dataclass(frozen=True)
class SampleLimits:
    max_candidates: int = 2000
    max_regions: int = 2000
    max_samples: int = DEFAULT_MAX_SAMPLES
    max_expansion: int = DEFAULT_MAX_EXPANSION

    def __post_init__(self):
        for name in ("max_candidates", "max_regions", "max_samples", "max_expansion"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise CadFailure("SAMPLING_LIMIT", f"{name} must be a finite nonnegative integer")


def _axis_count(length: float, spacing: float) -> int:
    ratio = length / spacing
    if not isfinite(ratio):
        raise CadFailure("SAMPLING_LIMIT", "sampling grid expansion limit exceeded")
    return max(0, max(1, ceil(ratio)) - 1)


def _grid_axes(poly: Polygon, spacing: float, *, point_limit: int | None = None):
    minx, miny, maxx, maxy = poly.bounds
    width, height = maxx - minx, maxy - miny
    nx = _axis_count(width, spacing)
    ny = _axis_count(height, spacing)
    if point_limit is not None and nx * ny > point_limit:
        raise CadFailure("SAMPLING_LIMIT", "sampling grid expansion limit exceeded")
    xs = [minx + spacing * i for i in range(1, nx + 1)]
    ys = [miny + spacing * i for i in range(1, ny + 1)]
    return xs, ys


def _grid(poly: Polygon, spacing: float, *, fallback: bool = True,
          point_limit: int | None = None):
    xs, ys = _grid_axes(poly, spacing, point_limit=point_limit)
    pts = [(x, y) for y in ys for x in xs if poly.contains(Point(x, y))]
    if not pts and fallback and poly.area:
        pts = [tuple(poly.representative_point().coords[0])]
    return sorted(set(pts))


def sample_candidates(model: BuildingModel, *, spacing_m: float, margin_m: float = 0.3,
                      limits: SampleLimits | None = None):
    limits = limits or SampleLimits()
    if not isfinite(spacing_m) or spacing_m <= 0 or not isfinite(margin_m) or margin_m < 0:
        raise CadFailure("SAMPLING_ARGUMENTS_INVALID", "spacing_m must be finite and positive and margin_m nonnegative")
    obstacles = tuple(Polygon(o.loop_m) for o in model.obstacles)
    result = []
    for room in sorted(model.rooms, key=lambda r: r.room_id):
        poly = Polygon(room.loop_m, room.holes_m)
        safe = poly.buffer(-margin_m)
        constraints = []
        if safe.is_empty:
            constraints.append("ROOM_NO_ADMISSIBLE_AREA")
        remaining = limits.max_candidates - len(result)
        if safe.is_empty:
            pts = []
        elif remaining < 0:
            raise CadFailure("SAMPLING_LIMIT", "candidate sampling limit exceeded")
        else:
            pts = _grid(safe, spacing_m, point_limit=remaining)
        for i, p in enumerate(pts):
            bad = any(o.covers(Point(p)) for o in obstacles)
            result.append(CandidatePosition(f"{room.room_id}:C{i:03d}", p, room.room_id, not bad,
                                            (("OBSTACLE",) if bad else ()),
                                            (f"room:{room.room_id}",)))
            if len(result) > limits.max_candidates:
                raise CadFailure("SAMPLING_LIMIT", "candidate sampling limit exceeded")
        if not pts and constraints:
            result.append(CandidatePosition(f"{room.room_id}:EMPTY", tuple(poly.representative_point().coords[0]),
                                            room.room_id, False, tuple(constraints),
                                            (f"room:{room.room_id}",)))
            if len(result) > limits.max_candidates:
                raise CadFailure("SAMPLING_LIMIT", "candidate sampling limit exceeded")
    return tuple(sorted(result, key=lambda c: c.candidate_id))


def protected_regions(model: BuildingModel, *, spacing_m: float,
                      limits: SampleLimits | None = None):
    limits = limits or SampleLimits()
    if not isfinite(spacing_m) or spacing_m <= 0:
        raise CadFailure("SAMPLING_ARGUMENTS_INVALID", "spacing_m must be finite and positive")
    if len(model.rooms) > limits.max_regions:
        raise CadFailure("SAMPLING_LIMIT", "protected region sampling limit exceeded")
    obstacles = tuple(Polygon(o.loop_m) for o in model.obstacles)
    result = []
    total_samples = 0
    for room in sorted(model.rooms, key=lambda r: r.room_id):
        if len(result) + 1 > limits.max_regions:
            raise CadFailure("SAMPLING_LIMIT", "protected region sampling limit exceeded")
        poly = Polygon(room.loop_m, room.holes_m)
        remaining = limits.max_samples - total_samples
        if remaining < 0:
            raise CadFailure("SAMPLING_LIMIT", "protected sample sampling limit exceeded")
        pts = tuple(_grid(poly, spacing_m, fallback=False, point_limit=remaining)) if poly.area else ()
        total_samples += len(pts)
        if total_samples > limits.max_samples:
            raise CadFailure("SAMPLING_LIMIT", "protected sample sampling limit exceeded")
        region_id = f"{room.room_id}:R"
        sample_ids = tuple(f"{region_id}:S{index:04d}" for index in range(len(pts)))
        statuses = tuple(
            SAMPLE_OCCUPIED if any(obstacle.covers(Point(point)) for obstacle in obstacles)
            else SAMPLE_REQUIRED
            for point in pts)
        classes = tuple(sorted(room.attributes.fire_classes))
        fire_class = classes[0] if len(classes) == 1 else None
        result.append(ProtectedRegion(region_id, room.room_id, pts, bool(pts), fire_class,
                                      classes, sample_ids, statuses))
    return tuple(result)
