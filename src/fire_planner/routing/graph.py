"""Build metric room-to-portal links, never inferring topology from display walls."""
from dataclasses import dataclass
from functools import cached_property
from math import dist, isfinite

import networkx as nx
from shapely import LineString, Point as ShapePoint, Polygon, union_all

from fire_planner.cad.diagnostics import CadFailure, Diagnostic, Severity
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
    return TraversableDomain(
        tuple(DomainRoom(r.room_id, Polygon(r.loop_m, r.holes_m)) for r in model.rooms),
        tuple(Polygon(o.loop_m) for o in model.obstacles),
    )


def build_graph(model: BuildingModel) -> RoutingGraph:
    domain = domain_from_model(model)
    centres = {r.room_id: r.polygon.representative_point().coords[0] for r in domain.rooms}
    nodes = [Node(ref, point, "room") for ref, point in centres.items()]
    edges, portals, diagnostics = [], [], []
    for door in model.doors:
        ref = door.door_id
        a, b = door.gap_start_m, door.gap_end_m
        if not all(map(isfinite, (*a, *b))):
            raise CadFailure("ROUTING_GEOMETRY_INVALID", "Nonfinite door endpoints")
        ends = ShapePoint(a), ShapePoint(b)
        midpoint = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
        nodes.append(Node(ref, midpoint, "door"))
        adjacent = [r for r in domain.rooms if all(
            r.polygon.exterior.distance(p) <= ADJACENCY_TOL_M for p in ends)]
        resolved = len(adjacent) == 2
        ids = tuple(r.room_id for r in adjacent) if resolved else (None, None)
        if not resolved:
            diagnostics.append(Diagnostic("PORTAL_NOT_ADJACENT", Severity.BLOCKING,
                                          "Gap must border exactly two rooms", (ref,)))
        open_gap = (resolved and door.traversable is True and door.review_state == ReviewState.CONFIRMED
                    and a != b and isfinite(door.width_m) and door.width_m > 0)
        portals.append(Portal(ref, *ids, midpoint, open_gap))
        if not open_gap:
            diagnostics.append(Diagnostic("PORTAL_NOT_TRAVERSABLE", Severity.BLOCKING,
                                          "Portal supplies no traversable link", (ref,)))
            continue
        linked = 0
        for r in adjacent:
            centre = centres[r.room_id]
            if r.covers_segment(centre, midpoint) and domain.contains_segment(centre, midpoint):
                length = dist(centre, midpoint)
                # Two directed records, one undirected NetworkX link.
                edges.extend((Edge(r.room_id, ref, length), Edge(ref, r.room_id, length)))
                linked += 1
        if open_gap and linked != 2:
            diagnostics.append(Diagnostic(
                "PORTAL_GRAPH_LINK_MISSING", Severity.BLOCKING,
                "Traversable portal is missing a room-side graph connection", (ref,)))
    graph = graph_from_edges(nodes, edges, portals)
    return RoutingGraph(graph.nodes, graph.edges, graph.portals, graph.network, tuple(diagnostics))
