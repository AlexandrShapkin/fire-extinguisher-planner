"""Convert human-reviewed source geometry to metres, without inferring portals."""
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from math import isfinite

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
    doors = tuple(DoorModel(did, metric(d.gap_start), metric(d.gap_end), d.width * k,
                            None, None, d.traversable, d.review_state)
                  for did, d in zip(door_ids, reviewed.doors, strict=True))
    obstacles = []
    for oid, obstacle in zip(obstacle_ids, reviewed.obstacles, strict=True):
        if oid not in reviewed.confirmed_obstacle_ids:
            raise CadFailure("MODEL_GEOMETRY_UNCONFIRMED", oid)
        # Current obstacle proposals are bounding boxes in source coordinates.
        x0, y0, x1, y1 = getattr(obstacle, "bbox", obstacle)
        loop = tuple(map(metric, ((x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0))))
        obstacles.append(ObstacleModel(oid, loop, Polygon(loop).area))
    unresolved = tuple(Diagnostic("UNRESOLVED_BOUNDARY", Severity.BLOCKING,
                                  "Open boundary needs review", (f"{floor_id}:unresolved:{i}",))
                       for i, _ in enumerate(reviewed.unresolved_loops))
    return BuildingModel("building-model-v1", reviewed.revision,
                         FloorModel(floor_id, k, "confirmed" if rooms else "review_required"),
                         tuple(rooms), tuple(walls), doors, tuple(obstacles),
                         Readiness(False, False, False), reviewed.diagnostics + unresolved,
                         (source_sha256, reviewed.sheet_ref))
