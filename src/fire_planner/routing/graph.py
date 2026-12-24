"""Build metric room-to-portal links, never inferring topology from display walls."""
from dataclasses import dataclass
from functools import cached_property
from math import dist, isfinite

import networkx as nx
from shapely import LineString, Point as ShapePoint, Polygon, union_all

from fire_planner.cad.diagnostics import CadFailure, Diagnostic, Severity
from fire_planner.geometry.openings import (
    OPENING_KINDS, analyse_opening, opening_blocked_by_wall_or_obstacle,
    route_segment_blocked_by_walls,
)
from fire_planner.geometry.raw_types import Point, ReviewState
from fire_planner.model.building import BuildingModel
from fire_planner.model.validation import validate_model

SEGMENT_TOL_M = 1e-9
ADJACENCY_TOL_M = 1e-6


def _segment(a: Point, b: Point):
    return ShapePoint(a) if a == b else LineString((a, b))


@dataclass(frozen=True)
class DomainRoom:
    room_id: str
    polygon: Polygon

    @cached_property
    def _buffered(self):
        # Exact coverage keeps the tolerance from admitting a wall crossing.
        return self.polygon

    def covers_segment(self, a: Point, b: Point) -> bool:
        return self._buffered.covers(_segment(a, b))


@dataclass(frozen=True)
class TraversableDomain:
    rooms: tuple[DomainRoom, ...]
    obstacles: tuple[Polygon, ...]
    walls: tuple[LineString, ...] = ()

    @cached_property
    def _area(self):
        return union_all([r.polygon for r in self.rooms]).difference(union_all(self.obstacles))

    @cached_property
    def _buffered(self):
        # Boundary contact is already included by covers; buffering would make
        # a segment just outside a wall appear traversable.
        return self._area

    def contains_point(self, point: Point) -> bool:
        """Endpoints must be strictly interior; no tolerance on this test."""
        return self._area.contains(ShapePoint(point))

    def contains_segment(self, a: Point, b: Point) -> bool:
        """Require one room to cover the segment and exclude obstacles."""
        segment = _segment(a, b)
        if route_segment_blocked_by_walls(a, b, self.walls):
            return False
        return (any(room.polygon.covers(segment) for room in self.rooms)
                and not any(obstacle.intersects(segment) for obstacle in self.obstacles))


@dataclass(frozen=True)
class Node:
    node_id: str
    point: Point
    kind: str

    def __post_init__(self):
        if self.kind not in {"room", "door"}:
            raise ValueError("Invalid routing node kind")


@dataclass(frozen=True)
class Edge:
    from_id: str
    to_id: str
    length_m: float


@dataclass(frozen=True)
class Portal:
    door_id: str
    room_from: str | None
    room_to: str | None
    midpoint: Point
    traversable: bool
    opening_kind: str = "internal"
    gap_start: Point | None = None
    gap_end: Point | None = None
    room_from_point: Point | None = None
    room_to_point: Point | None = None


@dataclass(frozen=True)
class RoutingGraph:
    nodes: tuple[Node, ...]
    edges: tuple[Edge, ...]
    portals: tuple[Portal, ...]
    network: nx.Graph
    diagnostics: tuple[Diagnostic, ...]


def graph_from_edges(nodes, edges, portals=()) -> RoutingGraph:
    """Analytical graph constructor: preserve supplied weights, infer no geometry."""
    nodes, edges = tuple(nodes), tuple(edges)
    network = nx.Graph()
    network.add_nodes_from(n.node_id for n in nodes)
    if len(network) != len(nodes):
        raise ValueError("Duplicate routing node ID")
    for e in edges:
        if e.from_id not in network or e.to_id not in network:
            raise ValueError("Unknown edge endpoint")
        if not isfinite(e.length_m) or e.length_m < 0:
            raise ValueError("Invalid metric weight")
        network.add_edge(e.from_id, e.to_id, weight=e.length_m)
    return RoutingGraph(nodes, edges, tuple(portals), nx.freeze(network), ())


def domain_from_model(model: BuildingModel) -> TraversableDomain:
    report = validate_model(model)
    if not report.geometry_ready or any(r.review_state != ReviewState.CONFIRMED for r in model.rooms):
        raise CadFailure("ROUTING_GEOMETRY_INVALID", "Confirmed metric geometry required")
    walls = tuple(LineString((w.start_m, w.end_m)) for w in model.walls
                  if w.start_m != w.end_m)
    return TraversableDomain(
        tuple(DomainRoom(r.room_id, Polygon(r.loop_m, r.holes_m)) for r in model.rooms),
        tuple(Polygon(o.loop_m) for o in model.obstacles),
        walls,
    )


def build_graph(model: BuildingModel) -> RoutingGraph:
    domain = domain_from_model(model)
    centres = {r.room_id: r.polygon.representative_point().coords[0] for r in domain.rooms}
    room_polygons = {r.room_id: r.polygon for r in domain.rooms}
    nodes = [Node(ref, point, "room") for ref, point in centres.items()]
    edges, portals, diagnostics = [], [], []
    for door in model.doors:
        ref = door.door_id
        a, b = door.gap_start_m, door.gap_end_m
        if not all(map(isfinite, (*a, *b))):
            raise CadFailure("ROUTING_GEOMETRY_INVALID", "Nonfinite door endpoints")
        nodes.append(Node(ref, ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2), "door"))
        kind = getattr(door, "opening_kind", "internal")
        geometry = None
        if kind in OPENING_KINDS and a != b:
            geometry = analyse_opening(room_polygons, a, b,
                                       opening_kind=kind, tolerance=ADJACENCY_TOL_M)
        resolved = geometry is not None
        if resolved and kind == "internal":
            if door.room_from is not None or door.room_to is not None:
                explicit = [r for r in (door.room_from, door.room_to) if r is not None]
                if (len(explicit) != 2 or len(set(explicit)) != 2
                        or set(explicit) != set(geometry.room_ids)):
                    resolved = False
        elif resolved and kind == "external_exit":
            if (door.room_to is not None
                    or (door.room_from is not None
                        and door.room_from != geometry.room_ids[0])):
                resolved = False
        if not resolved:
            diagnostics.append(Diagnostic("PORTAL_NOT_ADJACENT", Severity.BLOCKING,
                                          "Gap must border exactly two rooms or one explicit external exit",
                                          (ref,)))
        blocked = bool(resolved and opening_blocked_by_wall_or_obstacle(
            a, b, walls=domain.walls, obstacles=domain.obstacles))
        if blocked:
            diagnostics.append(Diagnostic("PORTAL_BLOCKED", Severity.BLOCKING,
                                          "Opening is blocked by a wall or obstacle", (ref,)))
        open_gap = (resolved and not blocked and door.traversable is True
                    and door.review_state == ReviewState.CONFIRMED
                    and a != b and isfinite(door.width_m) and door.width_m > 0)
        midpoint = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
        if resolved and kind == "internal":
            ids = geometry.room_ids
            if geometry.shared_boundary:
                from_point = to_point = midpoint
            else:
                def endpoint_for(room_id):
                    if geometry.room_at_start == room_id:
                        return a
                    if geometry.room_at_end == room_id:
                        return b
                    return None
                from_point = endpoint_for(ids[0])
                to_point = endpoint_for(ids[1])
            portal = Portal(ref, ids[0], ids[1], midpoint, open_gap, "internal",
                            a, b, from_point, to_point)
        elif resolved and kind == "external_exit":
            rid = geometry.room_ids[0]
            anchor = a if geometry.room_at_start == rid else b
            portal = Portal(ref, rid, None, midpoint, open_gap, "external_exit",
                            a, b, anchor, None)
        else:
            portal = Portal(ref, None, None, midpoint, False, kind, a, b, None, None)
        portals.append(portal)
        if not open_gap:
            diagnostics.append(Diagnostic("PORTAL_NOT_TRAVERSABLE", Severity.BLOCKING,
                                          "Portal supplies no traversable link", (ref,)))
            continue
        if kind == "external_exit":
            # Distinct external-exit semantics: never a room-to-room shortcut.
            continue
        if not resolved:
            continue
        linked = 0
        for rid in portal.room_from, portal.room_to:
            centre = centres.get(rid)
            endpoint = portal.room_from_point if rid == portal.room_from else portal.room_to_point
            if centre is None or endpoint is None:
                continue
            if portal.opening_kind == "internal" and portal.room_from_point == midpoint and portal.room_to_point == midpoint:
                if (room_polygons[rid].covers(LineString((centre, midpoint)))
                        and domain.contains_segment(centre, midpoint)):
                    length = dist(centre, midpoint)
                    edges.extend((Edge(rid, ref, length), Edge(ref, rid, length)))
                    linked += 1
            else:
                room_leg = LineString((centre, endpoint))
                if (endpoint != midpoint and room_polygons[rid].covers(room_leg)
                        and domain.contains_segment(centre, endpoint)):
                    length = dist(centre, endpoint) + dist(endpoint, midpoint)
                    edges.extend((Edge(rid, ref, length), Edge(ref, rid, length)))
                    linked += 1
        if linked != 2:
            diagnostics.append(Diagnostic(
                "PORTAL_GRAPH_LINK_MISSING", Severity.BLOCKING,
                "Traversable portal is missing a room-side graph connection", (ref,)))
    graph = graph_from_edges(nodes, edges, portals)
    return RoutingGraph(graph.nodes, graph.edges, graph.portals, graph.network, tuple(diagnostics))
