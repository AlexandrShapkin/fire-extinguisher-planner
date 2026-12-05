"""Visibility-graph detours inside one confirmed room."""
from math import dist
from typing import Sequence

import networkx as nx
from shapely import LineString, Point as ShapePoint, Polygon

from fire_planner.geometry.raw_types import Point


def _segment(a: Point, b: Point):
    return ShapePoint(a) if a == b else LineString((a, b))


def _outside_obstacles(segment, obstacles: Sequence[Polygon], tolerance: float) -> bool:
    for obstacle in obstacles:
        interior = segment.intersection(obstacle).difference(obstacle.boundary)
        if not interior.is_empty and interior.length > tolerance:
            return False
    return True


def _visible(room_polygon: Polygon, obstacles: Sequence[Polygon],
             a: Point, b: Point, tolerance: float) -> bool:
    segment = _segment(a, b)
    on_room_boundary = segment.intersection(room_polygon.boundary)
    return (room_polygon.buffer(tolerance).covers(segment)
            and (on_room_boundary.is_empty or on_room_boundary.length <= tolerance)
            and _outside_obstacles(segment, obstacles, tolerance))


def visibility_graph(
    room_polygon: Polygon,
    obstacles: Sequence[Polygon],
    points: Sequence[Point],
    *,
    tolerance: float = 1e-9,
) -> nx.Graph:
    """Return a deterministic complete visibility graph over ``points``."""
    graph = nx.Graph()
    ordered_obstacles = tuple(sorted(obstacles, key=lambda obstacle: obstacle.bounds))
    vertices = [tuple(point) for point in points]
    # ``enumerate`` yields (index, point) pairs; those are data, not node IDs.
    graph.add_nodes_from(range(len(vertices)))
    for left in range(len(vertices)):
        for right in range(left + 1, len(vertices)):
            if _visible(room_polygon, ordered_obstacles, vertices[left], vertices[right], tolerance):
                graph.add_edge(left, right, weight=dist(vertices[left], vertices[right]))
    return graph


def detour_path(
    start: Point,
    end: Point,
    *,
    room_polygon: Polygon,
    obstacles: Sequence[Polygon],
    tolerance: float = 1e-9,
) -> tuple[Point, ...] | None:
    """Find the shortest visibility-graph path between two points."""
    points: list[Point] = [tuple(start), tuple(end)]
    for obstacle in sorted(obstacles, key=lambda item: item.bounds):
        points.extend(tuple(vertex) for vertex in list(obstacle.exterior.coords)[:-1])
    graph = visibility_graph(room_polygon, obstacles, points, tolerance=tolerance)
    try:
        indexes = nx.shortest_path(graph, 0, 1, weight="weight", method="dijkstra")
    except (nx.NetworkXNoPath, nx.NodeNotFound):
        return None
    return tuple(points[index] for index in indexes)
