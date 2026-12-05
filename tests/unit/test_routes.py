from dataclasses import replace
from math import dist

import pytest
from shapely import Polygon, box

from fire_planner.routing.graph import (
    DomainRoom, Edge, Node, TraversableDomain, build_graph, domain_from_model, graph_from_edges,
)
from fire_planner.routing.routes import route
from fire_planner.cad.diagnostics import Diagnostic, Severity
from test_routing_graph import door, metric_model


# Graph-level references: a synthetic obstacle-free strip partitioned at
# successive midpoints. Links are supplied analytically, not inferred doors.
@pytest.mark.parametrize("connected", [True, False], ids=["PATH-EX-01", "PATH-EX-03"])
def test_reference_graph(connected):
    # Room graph nodes sit on the successive room boundaries so each checked
    # segment remains in one traversable room.
    nodes = tuple(Node(i, (x, 0), "room") for i, x in zip("ABCD", (0, 3.5, 10, 17.5)))
    edges = (Edge("A", "B", 7), Edge("B", "C", 6), Edge("C", "D", 9)) if connected else ()
    limits = (-1, 3.5, 10, 17.5, 23)
    domain = TraversableDomain(tuple(DomainRoom(i, box(a, -1, b, 1))
                                     for i, a, b in zip("ABCD", limits, limits[1:])), ())
    result = route(graph_from_edges(nodes, edges), domain, (0, 0), (22, 0))
    assert result.reachable == connected
    if connected:
        assert result.length_m == pytest.approx(22, abs=1e-9)
        assert [s[2] for s in result.checked_segments if s[2]] == [3.5, 6.5, 7.5, 4.5]
        assert result.length_m == sum(s[2] for s in result.checked_segments)
    else:
        assert (result.reason, result.path, result.length_m) == ("NO_PATH", (), None)


# Geometry-level references below all build their graph from a metric model.
def test_narrow_door_passes():
    m = metric_model(doors=(door(a=(4, 1.7), b=(4, 2.3)),))
    result = route(build_graph(m), domain_from_model(m), (1, 2), (7, 2))
    assert result.reachable
    assert result.length_m == pytest.approx(6, abs=1e-9)
    assert result.length_m == sum(s[2] for s in result.checked_segments)


@pytest.mark.parametrize("model, reason", [
    (metric_model(doors=(door(traversable=False),)), "NO_PATH"),
    (metric_model(obstacles=(box(2.5, 0, 3, 4),)), "ROUTE_SEARCH_INCOMPLETE"),
], ids=["closed-door", "split-room"])
def test_no_shortcut(model, reason):
    result = route(build_graph(model), domain_from_model(model), (1, 2), (7, 2))
    assert (result.reachable, result.reason, result.path) == (False, reason, ())


def test_incomplete_portal_graph_is_not_reported_as_no_path():
    m = metric_model(obstacles=(box(1.5, 0, 2.5, 4),))
    result = route(build_graph(m), domain_from_model(m), (1, 2), (7, 2))
    assert not result.reachable
    assert result.reason == "ROUTE_SEARCH_INCOMPLETE"


@pytest.mark.parametrize("start", [(1.5, 1.5), (0, 0)])
def test_hole_and_boundary_outside(start):
    p = Polygon(box(0, 0, 4, 4).exterior, [box(1, 1, 2, 2).exterior])
    m = metric_model((p,), ())
    result = route(build_graph(m), domain_from_model(m), start, (3, 3))
    assert not result.reachable and result.reason == "ROUTE_OUTSIDE_DOMAIN" and not result.path


def test_invalid_endpoint_connector_records_indices():
    m = metric_model(obstacles=(box(1.25, 0, 1.75, 4),))
    result = route(build_graph(m), domain_from_model(m), (1, 2), (7, 2))
    assert not result.reachable and not result.path
    assert result.reason == "ROUTE_LEG_DETOUR_UNAVAILABLE"


def test_same_room_direct():
    m = metric_model()
    result = route(build_graph(m), domain_from_model(m), (1, 1), (2, 3))
    assert result.path == ((1, 1), (2, 3))
    assert result.length_m == pytest.approx(5**0.5, abs=1e-9)
    assert result.length_m == sum(s[2] for s in result.checked_segments)


def test_same_room_obstacle_reports_distinct_direct_path_block():
    m = metric_model((box(0, 0, 4, 4),), (), (box(1.5, 0, 2.5, 4),))
    result = route(build_graph(m), domain_from_model(m), (1, 2), (3, 2))
    assert not result.reachable
    assert result.reason == "OBSTACLE_BLOCKS_DIRECT_PATH"
    assert result.path == () and result.length_m is None


def test_corridor_twenty_metres_not_five():
    # Two adjacent rooms have no door between them. The corridor along their
    # northern walls has two cells connected at x=2.5 (the turn nodes).
    rooms = (box(-2.5, -1, 2.5, 7), box(2.5, -1, 7.5, 7))
    corridor = (box(-2.5, 7, 2.5, 8), box(2.5, 7, 7.5, 8))
    doors = (door("west", (-0.3, 7), (0.3, 7)), door("east", (4.7, 7), (5.3, 7)),
             door("middle", (2.5, 7.2), (2.5, 7.8)))
    m = metric_model(rooms + corridor, doors)
    g, domain = build_graph(m), domain_from_model(m)
    start, end = (0, 0), (5, 0)
    result = route(g, domain, start, end)
    assert route(g, domain, start, end) == result
    assert result.path == (start, (0, 3), (0, 7), (0, 7.5), (2.5, 7.5), (5, 7.5),
                           (5, 7), (5, 3), end)
    assert all(domain.contains_segment(a, b) for a, b, _ in result.checked_segments)
    assert sum(s[2] for s in result.checked_segments) == result.length_m == 20.0
    assert dist(start, end) == 5.0


def test_valid_route_ignores_unrelated_incomplete_portal_diagnostic():
    m = metric_model(doors=(door(a=(4, 1.7), b=(4, 2.3)),))
    graph = build_graph(m)
    graph = replace(graph, diagnostics=(Diagnostic("PORTAL_GRAPH_LINK_MISSING", Severity.WARNING, "unrelated"),))
    result = route(graph, domain_from_model(m), (1, 2), (7, 2))
    assert result.reachable is True
    assert result.reason == "REACHABLE"
