"""Shortest paths on the supplied graph, followed by metric segment checks."""
from dataclasses import dataclass
from math import dist

import networkx as nx
from shapely import LineString, Point as ShapePoint

from fire_planner.cad.diagnostics import Diagnostic, Severity
from fire_planner.geometry.openings import (
    opening_blocked_by_wall_or_obstacle, route_segment_blocked_by_walls,
)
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


def _segment_valid(room, obstacles, a: Point, b: Point, tolerance=1e-9, walls=()) -> bool:
    segment = ShapePoint(a) if a == b else LineString((a, b))
    interior = [segment.intersection(obstacle).difference(obstacle.boundary)
                for obstacle in obstacles]
    return (room.polygon.buffer(tolerance).covers(segment)
            and all(item.is_empty or item.length <= tolerance for item in interior)
            and not route_segment_blocked_by_walls(a, b, tuple(walls), tolerance=tolerance))


def _room_leg(a, b, room, obstacles, walls=()):
    if _segment_valid(room, obstacles, a, b, walls=walls):
        return (a, b)
    return detour_path(a, b, room_polygon=room.polygon, obstacles=obstacles, walls=walls)


def _portal_endpoint(portal, room_id):
    if portal is None or room_id is None or portal.opening_kind != "internal":
        return None
    if portal.room_from == room_id:
        return portal.room_from_point
    if portal.room_to == room_id:
        return portal.room_to_point
    return None


def _audited_opening_segment(a, b, portals, domain) -> bool:
    segment = ShapePoint(a) if a == b else LineString((a, b))
    for portal in portals:
        if (not portal.traversable or portal.opening_kind != "internal"
                or portal.gap_start is None or portal.gap_end is None):
            continue
        if opening_blocked_by_wall_or_obstacle(
                portal.gap_start, portal.gap_end,
                walls=domain.walls, obstacles=domain.obstacles):
            continue
        gap = LineString((portal.gap_start, portal.gap_end))
        try:
            if gap.distance(segment) <= 1e-7 and gap.buffer(1e-7).covers(segment):
                return True
        except Exception:
            continue
    return False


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
            source, domain.obstacles, start, end, walls=domain.walls)):
        path = (start, end)
    elif source.room_id == target.room_id:
        path = detour_path(start, end, room_polygon=source.polygon,
                           obstacles=domain.obstacles, walls=domain.walls)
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
        nodes = {n.node_id: n for n in graph.nodes}
        portals = {p.door_id: p for p in graph.portals}
        raw_points = [start, *(nodes[i].point for i in ids), end]
        raw_ids = [None, *ids, None]
        expanded = [raw_points[0]]

        def append(point):
            if expanded[-1] != point:
                expanded.append(point)

        for index in range(len(raw_points) - 1):
            a, b = raw_points[index], raw_points[index + 1]
            left = nodes.get(raw_ids[index]) if raw_ids[index] is not None else None
            right = nodes.get(raw_ids[index + 1]) if raw_ids[index + 1] is not None else None
            left_door = left is not None and left.kind == "door"
            right_door = right is not None and right.kind == "door"
            handled = False
            if right_door and not left_door:
                room_id = left.node_id if left is not None and left.kind == "room" else None
                portal = portals.get(right.node_id)
                endpoint = _portal_endpoint(portal, room_id)
                if portal is not None and endpoint is not None and endpoint != portal.midpoint:
                    room = next((r for r in domain.rooms if r.room_id == room_id), None)
                    if room is None:
                        return _failure("ROUTE_LEG_DETOUR_UNAVAILABLE",
                                        "A room leg has no validated detour")
                    leg = _room_leg(a, endpoint, room, domain.obstacles, domain.walls)
                    if leg is None:
                        return _failure("ROUTE_LEG_DETOUR_UNAVAILABLE",
                                        "A room leg has no validated detour")
                    for point in leg[1:]:
                        append(point)
                    append(portal.midpoint)
                    handled = True
            if left_door and not right_door:
                room_id = right.node_id if right is not None and right.kind == "room" else None
                portal = portals.get(left.node_id)
                endpoint = _portal_endpoint(portal, room_id)
                if portal is not None and endpoint is not None and endpoint != portal.midpoint:
                    append(endpoint)
                    room = next((r for r in domain.rooms if r.room_id == room_id), None)
                    if room is None:
                        return _failure("ROUTE_LEG_DETOUR_UNAVAILABLE",
                                        "A room leg has no validated detour")
                    leg = _room_leg(endpoint, b, room, domain.obstacles, domain.walls)
                    if leg is None:
                        return _failure("ROUTE_LEG_DETOUR_UNAVAILABLE",
                                        "A room leg has no validated detour")
                    for point in leg[1:]:
                        append(point)
                    handled = True
            if handled:
                continue
            room = next((candidate for candidate in domain.rooms
                         if candidate.polygon.covers(ShapePoint(a))
                         and candidate.polygon.covers(ShapePoint(b))), None)
            leg = _room_leg(a, b, room, domain.obstacles, domain.walls) if room is not None else None
            if leg is None:
                return _failure("ROUTE_LEG_DETOUR_UNAVAILABLE",
                                "A room leg has no validated detour")
            for point in leg[1:]:
                append(point)
        path = tuple(expanded)
    checked = []
    for i, (a, b) in enumerate(zip(path, path[1:])):
        # Endpoint connectors cannot use the union to cut through a neighbouring room.
        valid = any(_segment_valid(room, domain.obstacles, a, b, walls=domain.walls)
                    for room in domain.rooms)
        if not valid:
            valid = _audited_opening_segment(a, b, graph.portals, domain)
        if i == 0:
            valid = valid and source.covers_segment(a, b)
        if i == len(path) - 2:
            valid = valid and target.covers_segment(a, b)
        if not valid:
            return _failure("ROUTE_SEGMENT_INVALID", f"Invalid segment ({i}, {i + 1})",
                            (f"path:{i}", f"path:{i + 1}"))
        checked.append((a, b, dist(a, b)))
    return RouteResult(True, path, sum(s[2] for s in checked), "REACHABLE", tuple(checked), ())
