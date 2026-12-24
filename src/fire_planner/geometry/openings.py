"""Explicit adjacency and blocking checks for reviewed internal openings and
external exits.  No topology is inferred from unconfirmed wall geometry."""
from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from typing import Mapping

from shapely.errors import GEOSException
from shapely.geometry import LineString, Point, Polygon

OPENING_KINDS = frozenset({"internal", "external_exit"})


@dataclass(frozen=True, slots=True)
class OpeningGeometry:
    room_ids: tuple[str, ...]
    opening_kind: str
    shared_boundary: bool
    room_at_start: str | None = None
    room_at_end: str | None = None


def _point(value) -> tuple[float, float] | None:
    if not isinstance(value, (tuple, list)) or len(value) != 2:
        return None
    x, y = value
    if isinstance(x, bool) or isinstance(y, bool):
        return None
    try:
        fx, fy = float(x), float(y)
    except (TypeError, ValueError):
        return None
    if not (isfinite(fx) and isfinite(fy)):
        return None
    return fx, fy


def analyse_opening(rooms: Mapping[str, Polygon], start, end, *,
                    opening_kind: str = "internal",
                    tolerance: float = 1e-6) -> OpeningGeometry | None:
    """Return unambiguous explicit adjacency for a gap segment or ``None``.

    Internal openings accept the legacy shared-boundary form (both endpoints
    on the common exterior of exactly two rooms) and the separated-contour form
    (one endpoint uniquely on each of two distinct room exteriors).  An external
    exit requires explicit ``opening_kind="external_exit"`` with one endpoint
    uniquely on one room exterior and the other strictly outside every room.
    """
    if opening_kind not in OPENING_KINDS or not isfinite(tolerance) or tolerance <= 0:
        return None
    a, b = _point(start), _point(end)
    if a is None or b is None or a == b:
        return None
    segment = LineString((a, b))
    try:
        if not segment.is_valid or segment.length <= 0:
            return None
    except GEOSException:
        return None
    room_items = [(rid, poly) for rid, poly in rooms.items()
                  if isinstance(rid, str) and isinstance(poly, Polygon) and poly.is_valid]
    if not room_items:
        return None
    try:
        start_on = [rid for rid, poly in room_items
                    if poly.exterior.distance(Point(a)) <= tolerance]
        end_on = [rid for rid, poly in room_items
                  if poly.exterior.distance(Point(b)) <= tolerance]
        shared = [rid for rid, poly in room_items
                  if poly.exterior.buffer(tolerance).covers(segment)]
        for poly in (p for _, p in room_items):
            intrudes = segment.intersection(poly).difference(poly.boundary)
            if not intrudes.is_empty and intrudes.length > tolerance:
                return None
        if opening_kind == "internal":
            if len(shared) == 2 and set(start_on) | set(end_on) == set(shared):
                ids = tuple(rid for rid, _ in room_items if rid in set(shared))
                return OpeningGeometry(ids, "internal", True)
            if len(start_on) == 1 and len(end_on) == 1 and start_on[0] != end_on[0]:
                chosen = {start_on[0], end_on[0]}
                ids = tuple(rid for rid, _ in room_items if rid in chosen)
                return OpeningGeometry(ids, "internal", False, start_on[0], end_on[0])
            return None
        # Explicit external exit: exactly one endpoint is uniquely anchored on
        # one room exterior; the other must be outside every room polygon.
        if len(start_on) == 1 and not end_on and not any(
                poly.covers(Point(b)) for _, poly in room_items):
            return OpeningGeometry((start_on[0],), "external_exit", False, start_on[0], None)
        if len(end_on) == 1 and not start_on and not any(
                poly.covers(Point(a)) for _, poly in room_items):
            return OpeningGeometry((end_on[0],), "external_exit", False, None, end_on[0])
        return None
    except (GEOSException, ValueError):
        return None


def opening_blocked_by_wall_or_obstacle(start, end, *,
                                       walls: tuple[LineString, ...] = (),
                                       obstacles: tuple[Polygon, ...] = ()) -> bool:
    """An opening may touch a wall at its endpoints, never cross or overlap it."""
    a, b = _point(start), _point(end)
    if a is None or b is None or a == b:
        return True
    segment = LineString((a, b))
    try:
        for wall in walls:
            if wall.is_empty:
                continue
            overlap = wall.intersection(segment).difference(segment.boundary)
            if not overlap.is_empty:
                return True
        for obstacle in obstacles:
            if obstacle.is_empty:
                continue
            if obstacle.intersects(segment):
                return True
    except (GEOSException, ValueError):
        return True
    return False


def route_segment_blocked_by_walls(a, b, walls: tuple[LineString, ...] = (),
                                   *, tolerance: float = 1e-9) -> bool:
    """Walls block traversed segments except at a route endpoint contact."""
    if not walls:
        return False
    pa, pb = _point(a), _point(b)
    if pa is None or pb is None:
        return True
    segment = LineString((pa, pb)) if pa != pb else Point(pa)
    try:
        for wall in walls:
            if wall.is_empty:
                continue
            inter = wall.intersection(segment)
            if inter.is_empty:
                continue
            parts = list(inter.geoms) if hasattr(inter, "geoms") else [inter]
            for part in parts:
                if part.is_empty:
                    continue
                if part.geom_type in {"LineString", "LinearRing", "Polygon"}:
                    if part.area > 0 or part.length > tolerance:
                        return True
                    # Zero-length linear intersection falls through to point test.
                elif part.geom_type != "Point":
                    if part.length > tolerance:
                        return True
                    return True
                if pa != pb and segment.boundary.distance(part) <= tolerance:
                    continue
                return True
    except (GEOSException, ValueError):
        return True
    return False
