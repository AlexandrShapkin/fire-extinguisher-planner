"""Convert human-reviewed source geometry to metres, without inferring portals."""
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from math import isfinite
from numbers import Real

from shapely.geometry import Polygon

from fire_planner.cad.diagnostics import CadFailure, Diagnostic, Severity
from fire_planner.cad.scale_types import ScaleResolution, ScaleState
from fire_planner.geometry.raw_types import Point, ReviewState
from fire_planner.geometry.review import ReviewedGeometry

Loop = tuple[Point, ...]


@dataclass(frozen=True)
class RoomAttributes:
    fire_classes: tuple[str, ...] = ()
    category: str | None = None
    purpose: str | None = None
    aupt: bool | None = None


@dataclass(frozen=True)
class RoomModel:
    room_id: str
    loop_m: Loop
    holes_m: tuple[Loop, ...]
    area_m2: float
    origin_ref: tuple[str, ...]
    review_state: ReviewState
    attributes: RoomAttributes


@dataclass(frozen=True)
class WallModel:
    wall_id: str
    start_m: Point
    end_m: Point
    kind: str
    evidence: tuple[str, ...]


@dataclass(frozen=True)
class DoorModel:
    door_id: str
    gap_start_m: Point
    gap_end_m: Point
    width_m: float
    room_from: str | None
    room_to: str | None
    traversable: bool
    review_state: ReviewState
    opening_kind: str = "internal"


@dataclass(frozen=True)
class ObstacleModel:
    obstacle_id: str
    loop_m: Loop
    area_m2: float


@dataclass(frozen=True)
class FloorModel:
    floor_id: str
    scale_metres_per_unit: float
    model_status: str


@dataclass(frozen=True)
class Readiness:
    geometry_ready: bool
    routing_ready: bool
    normative_ready: bool


@dataclass(frozen=True)
class BuildingModel:
    schema_version: str
    revision: int
    floor: FloorModel
    rooms: tuple[RoomModel, ...]
    walls: tuple[WallModel, ...]
    doors: tuple[DoorModel, ...]
    obstacles: tuple[ObstacleModel, ...]
    readiness: Readiness
    diagnostics: tuple[Diagnostic, ...]
    source_refs: tuple[str, ...]

    def to_dict(self) -> dict:
        return asdict(self)


def build_building_model(reviewed: ReviewedGeometry, *, scale: ScaleResolution,
                         floor_id: str = "F1", source_sha256: str,
                         attributes: Mapping[str, RoomAttributes] | None = None) -> BuildingModel:
    """Readiness is provisional (all false); validate_model is authoritative."""
    k = scale.metres_per_unit
    if scale.state is not ScaleState.CONFIRMED or k is None or not isfinite(k) or k <= 0:
        raise CadFailure("SCALE_NOT_CONFIRMED", "A confirmed finite positive scale is required")
    if reviewed.revision <= 0:
        raise CadFailure("MODEL_REVISION_INVALID", "A reviewed revision is required")
    if source_sha256 != reviewed.source_sha256 or not reviewed.sheet_ref:
        raise CadFailure("MODEL_SOURCE_INVALID", "Review must identify the same source and its sheet")

    def metric(point: Point) -> Point:
        x, y = point
        return x * k, y * k

    room_ids, wall_ids, door_ids, obstacle_ids = reviewed.candidate_ids
    rooms = []
    for rid, room in zip(room_ids, reviewed.rooms, strict=True):
        if room.review_state is not ReviewState.CONFIRMED:
            raise CadFailure("MODEL_GEOMETRY_UNCONFIRMED", rid)
        shell = tuple(map(metric, room.loop))
        holes = tuple(tuple(map(metric, h)) for h in room.holes)
        rooms.append(RoomModel(rid, shell, holes, Polygon(shell, holes).area,
                               room.provenance_refs, room.review_state,
                               (attributes or {}).get(rid, RoomAttributes())))
    walls = []
    for wid, wall in zip(wall_ids, reviewed.walls, strict=True):
        if wall.review_state is not ReviewState.CONFIRMED:
            raise CadFailure("MODEL_GEOMETRY_UNCONFIRMED", wid)
        # The merged display segment can span a door gap. Keep physical spans.
        for i, span in enumerate(wall.spans):
            walls.append(WallModel(f"{wid}:{i}", metric(span.start), metric(span.end),
                                   wall.kind, wall.evidence))
    doors = []
    for did, d in zip(door_ids, reviewed.doors, strict=True):
        kind = getattr(d, "opening_kind", "internal")
        if kind not in {"internal", "external_exit"}:
            raise CadFailure("MODEL_GEOMETRY_INVALID", f"{did} opening kind is invalid")
        explicit = tuple(getattr(d, "room_ids", ()))
        if kind == "internal" and len(explicit) == 2:
            room_from, room_to = explicit
        elif kind == "external_exit" and len(explicit) == 1:
            room_from, room_to = explicit[0], None
        else:
            room_from = room_to = None
        doors.append(DoorModel(did, metric(d.gap_start), metric(d.gap_end), d.width * k,
                               room_from, room_to, d.traversable, d.review_state, kind))
    doors = tuple(doors)
    obstacles = []
    for oid, obstacle in zip(obstacle_ids, reviewed.obstacles, strict=True):
        if oid not in reviewed.confirmed_obstacle_ids:
            raise CadFailure("MODEL_GEOMETRY_UNCONFIRMED", oid)
        raw_loop = None
        if hasattr(obstacle, "loop"):
            raw_loop = tuple(obstacle.loop)
        elif hasattr(obstacle, "points"):
            raw_loop = tuple(tuple(point) for point in obstacle.points)
        elif hasattr(obstacle, "shell"):
            raw_loop = tuple(tuple(point) for point in obstacle.shell)
        elif (isinstance(obstacle, (tuple, list)) and len(obstacle) >= 3 and
              all(isinstance(point, (tuple, list)) and len(point) == 2 for point in obstacle)):
            raw_loop = tuple(tuple(point) for point in obstacle)
        elif isinstance(obstacle, (tuple, list)) and len(obstacle) == 4:
            x0, y0, x1, y1 = obstacle
            if any(isinstance(v, bool) or not isinstance(v, Real) or not isfinite(v) for v in (x0, y0, x1, y1)) or x0 >= x1 or y0 >= y1:
                raise CadFailure("MODEL_GEOMETRY_INVALID", f"{oid} rectangular obstacle is invalid")
            loop = tuple(map(metric, ((float(x0), float(y0)), (float(x1), float(y0)),
                                      (float(x1), float(y1)), (float(x0), float(y1)),
                                      (float(x0), float(y0)))))
            obstacles.append(ObstacleModel(oid, loop, Polygon(loop).area))
            continue
        else:
            raise CadFailure("MODEL_GEOMETRY_INVALID", f"{oid} obstacle geometry is invalid")
        if len(raw_loop) < 3:
            raise CadFailure("MODEL_GEOMETRY_INVALID", f"{oid} polygon obstacle is invalid")
        if raw_loop[0] != raw_loop[-1]:
            raw_loop = raw_loop + (raw_loop[0],)
        loop = tuple(map(metric, raw_loop))
        polygon = Polygon(loop)
        if not polygon.is_valid or not polygon.is_simple or polygon.area <= 0:
            raise CadFailure("MODEL_GEOMETRY_INVALID", f"{oid} polygon obstacle is invalid")
        obstacles.append(ObstacleModel(oid, loop, polygon.area))
    unresolved = tuple(Diagnostic("UNRESOLVED_BOUNDARY", Severity.BLOCKING,
                                  "Open boundary needs review", (f"{floor_id}:unresolved:{i}",))
                       for i, _ in enumerate(reviewed.unresolved_loops))
    return BuildingModel("building-model-v1", reviewed.revision,
                         FloorModel(floor_id, k, "confirmed" if rooms else "review_required"),
                         tuple(rooms), tuple(walls), doors, tuple(obstacles),
                         Readiness(False, False, False), reviewed.diagnostics + unresolved,
                         (source_sha256, reviewed.sheet_ref))
