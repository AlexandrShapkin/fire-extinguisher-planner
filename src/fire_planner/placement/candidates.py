"""Deterministic sampled placement candidates."""
from dataclasses import dataclass
from math import ceil
from shapely.geometry import Point, Polygon
from fire_planner.model.building import BuildingModel

@dataclass(frozen=True)
class CandidatePosition:
    candidate_id: str
    point_m: tuple[float,float]
    room_id: str
    admissible: bool
    constraints: tuple[str,...] = ()
    evidence: tuple[str,...] = ()
    mount_height_m: float | None = None

@dataclass(frozen=True)
class ProtectedRegion:
    region_id: str
    room_id: str
    points: tuple[tuple[float,float],...]
    sampled: bool = True
    fire_class: str | None = None


def _grid(poly: Polygon, spacing: float):
    minx,miny,maxx,maxy=poly.bounds
    xs=[minx + spacing*i for i in range(1, max(1,ceil((maxx-minx)/spacing)))]
    ys=[miny + spacing*i for i in range(1, max(1,ceil((maxy-miny)/spacing)))]
    pts=[(x,y) for y in ys for x in xs if poly.contains(Point(x,y))]
    if not pts and poly.area: pts=[tuple(poly.representative_point().coords[0])]
    return sorted(set(pts))

def sample_candidates(model: BuildingModel, *, spacing_m: float, margin_m: float=0.3, max_per_room: int=50):
    if spacing_m <= 0 or margin_m < 0: raise ValueError("spacing_m must be positive and margin_m nonnegative")
    obstacles=tuple(Polygon(o.loop_m) for o in model.obstacles)
    result=[]
    for room in sorted(model.rooms,key=lambda r:r.room_id):
        poly=Polygon(room.loop_m,room.holes_m)
        safe=poly.buffer(-margin_m)
        constraints=[]
        if safe.is_empty: constraints.append("ROOM_NO_ADMISSIBLE_AREA")
        pts=_grid(safe,spacing_m)[:max_per_room] if not safe.is_empty else []
        for i,p in enumerate(pts):
            bad=any(o.covers(Point(p)) for o in obstacles)
            result.append(CandidatePosition(f"{room.room_id}:C{i:03d}",p,room.room_id,not bad, (("OBSTACLE",) if bad else ()), (f"room:{room.room_id}",)))
        if not pts and constraints:
            result.append(CandidatePosition(f"{room.room_id}:EMPTY", tuple(poly.representative_point().coords[0]),room.room_id,False,tuple(constraints),(f"room:{room.room_id}",)))
    return tuple(sorted(result,key=lambda c:c.candidate_id))

def protected_regions(model: BuildingModel, *, spacing_m: float):
    result=[]
    for room in sorted(model.rooms,key=lambda r:r.room_id):
        poly=Polygon(room.loop_m,room.holes_m); pts=tuple(_grid(poly,spacing_m))
        classes=tuple(sorted(room.attributes.fire_classes)); fc=classes[0] if len(classes)==1 else None
        result.append(ProtectedRegion(f"{room.room_id}:R",room.room_id,pts,True,fc))
    return tuple(result)
