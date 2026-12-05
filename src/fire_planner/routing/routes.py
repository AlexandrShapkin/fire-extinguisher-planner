"""Shortest paths on the supplied graph, followed by metric segment checks."""
from dataclasses import dataclass
from math import dist

import networkx as nx
from shapely import LineString, Point as ShapePoint

from fire_planner.cad.diagnostics import Diagnostic, Severity
from fire_planner.geometry.raw_types import Point
from .detour import detour_path
from .graph import RoutingGraph, TraversableDomain


@dataclass(frozen=True)
class RouteResult:
    reachable: bool
    path: tuple[Point, ...]
    length_m: float | None
    reason: str
    checked_segments: tuple[tuple[Point, Point, float], ...]
    diagnostics: tuple[Diagnostic, ...]


def _failure(reason, message, refs=(), diagnostics=()):
    return RouteResult(False, (), None, reason, (),
                       tuple(diagnostics) + (Diagnostic(reason, Severity.BLOCKING, message, refs),))


def _segment_valid(room, obstacles, a: Point, b: Point, tolerance=1e-9) -> bool:
    segment = ShapePoint(a) if a == b else LineString((a, b))
    interior = [segment.intersection(obstacle).difference(obstacle.boundary)
                for obstacle in obstacles]
    return (room.polygon.buffer(tolerance).covers(segment)
            and all(item.is_empty or item.length <= tolerance for item in interior))


def _room_leg(a, b, room, obstacles):
    if _segment_valid(room, obstacles, a, b):
        return (a, b)
    return detour_path(a, b, room_polygon=room.polygon, obstacles=obstacles)


def route(graph: RoutingGraph, domain: TraversableDomain, start: Point, end: Point) -> RouteResult:
    for point in (start, end):
        if not domain.contains_point(point):
            return _failure("ROUTE_OUTSIDE_DOMAIN", "Endpoint outside the walkable interior")
    # A shared wall is not an implicit entry point to either room.
    rooms = [next((r for r in domain.rooms if r.polygon.contains(ShapePoint(p))), None)
             for p in (start, end)]
    source, target = rooms
    if source is None or target is None:
        return _failure("ROUTE_OUTSIDE_DOMAIN", "Endpoint not inside a room")
    if (source.room_id == target.room_id and _segment_valid(
            source, domain.obstacles, start, end)):
        path = (start, end)
    elif source.room_id == target.room_id:
        path = detour_path(start, end, room_polygon=source.polygon,
                           obstacles=domain.obstacles)
        if path is None:
            return _failure("OBSTACLE_BLOCKS_DIRECT_PATH",
                            "The direct path is blocked inside one room")
    else:
        try:
            ids = nx.shortest_path(graph.network, source.room_id, target.room_id,
                                   weight="weight", method="dijkstra")
        except (nx.NetworkXNoPath, nx.NodeNotFound):
            incomplete = tuple(d for d in graph.diagnostics if d.code == "PORTAL_GRAPH_LINK_MISSING")
            if incomplete:
                return _failure("ROUTE_SEARCH_INCOMPLETE",
                                "Portal topology is incomplete; reachability is unverified",
                                (source.room_id, target.room_id), incomplete)
            return _failure("NO_PATH", "No traversable connection", (source.room_id, target.room_id))
        points = {n.node_id: n.point for n in graph.nodes}
        raw_path = (start, *(points[i] for i in ids), end)
        expanded = [raw_path[0]]
        for a, b in zip(raw_path, raw_path[1:]):
            room = next((candidate for candidate in domain.rooms
                         if candidate.polygon.covers(ShapePoint(a))
                         and candidate.polygon.covers(ShapePoint(b))), None)
            leg = _room_leg(a, b, room, domain.obstacles) if room is not None else None
            if leg is None:
                return _failure("ROUTE_LEG_DETOUR_UNAVAILABLE",
                                "A room leg has no validated detour")
            expanded.extend(leg[1:])
        path = tuple(expanded)
    checked = []
    for i, (a, b) in enumerate(zip(path, path[1:])):
        # Endpoint connectors cannot use the union to cut through a neighbouring room.
        valid = any(_segment_valid(room, domain.obstacles, a, b)
                    for room in domain.rooms)
        if i == 0:
            valid = valid and source.covers_segment(a, b)
        if i == len(path) - 2:
            valid = valid and target.covers_segment(a, b)
        if not valid:
            return _failure("ROUTE_SEGMENT_INVALID", f"Invalid segment ({i}, {i + 1})",
                            (f"path:{i}", f"path:{i + 1}"))
        checked.append((a, b, dist(a, b)))
    return RouteResult(True, path, sum(s[2] for s in checked), "REACHABLE", tuple(checked), ())
