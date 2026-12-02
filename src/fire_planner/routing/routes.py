"""Shortest paths on the supplied graph, followed by metric segment checks."""
from dataclasses import dataclass
from math import dist

import networkx as nx
from shapely import Point as ShapePoint

from fire_planner.cad.diagnostics import Diagnostic, Severity
from fire_planner.geometry.raw_types import Point
from .graph import RoutingGraph, TraversableDomain


@dataclass(frozen=True)
class RouteResult:
    reachable: bool
    path: tuple[Point, ...]
    length_m: float | None
    reason: str
    checked_segments: tuple[tuple[Point, Point, float], ...]
    diagnostics: tuple[Diagnostic, ...]


def _failure(reason, message, refs=()):
    return RouteResult(False, (), None, reason, (),
                       (Diagnostic(reason, Severity.BLOCKING, message, refs),))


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
    if (source.room_id == target.room_id and source.covers_segment(start, end)
            and domain.contains_segment(start, end)):
        path = (start, end)
    elif source.room_id == target.room_id:
        # The baseline has one node per room and cannot construct an
        # intra-room obstacle detour.  Never turn that limitation into a
        # fabricated route through the room graph.
        return _failure("OBSTACLE_BLOCKS_DIRECT_PATH",
                        "The direct path is blocked inside one room")
    else:
        try:
            ids = nx.shortest_path(graph.network, source.room_id, target.room_id,
                                   weight="weight", method="dijkstra")
        except (nx.NetworkXNoPath, nx.NodeNotFound):
            return _failure("NO_PATH", "No traversable connection", (source.room_id, target.room_id))
        points = {n.node_id: n.point for n in graph.nodes}
        path = (start, *(points[i] for i in ids), end)
    checked = []
    for i, (a, b) in enumerate(zip(path, path[1:])):
        # Endpoint connectors cannot use the union to cut through a neighbouring room.
        valid = domain.contains_segment(a, b)
        if i == 0:
            valid = valid and source.covers_segment(a, b)
        if i == len(path) - 2:
            valid = valid and target.covers_segment(a, b)
        if not valid:
            return _failure("ROUTE_SEGMENT_INVALID", f"Invalid segment ({i}, {i + 1})",
                            (f"path:{i}", f"path:{i + 1}"))
        checked.append((a, b, dist(a, b)))
    return RouteResult(True, path, sum(s[2] for s in checked), "REACHABLE", tuple(checked), ())
