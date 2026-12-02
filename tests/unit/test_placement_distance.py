from fire_planner.placement.distance import build_distance_matrix
from fire_planner.placement import CandidatePosition, ProtectedRegion
from test_routing_graph import metric_model
from fire_planner.routing.graph import graph_from_edges, Node, Edge, TraversableDomain, DomainRoom
from shapely import box


def test_unreachable_is_explicit(monkeypatch):
    model = metric_model((box(0, 0, 4, 4), box(4, 0, 8, 4)), ())
    c = CandidatePosition("c", (1, 1), "0", True)
    r = ProtectedRegion("r", "1", ((7, 3),), True, "A")
    monkeypatch.setattr("fire_planner.placement.distance.build_graph",
                        lambda m: graph_from_edges((Node("0", (2, 2), "room"),), ()))
    assert build_distance_matrix(model, (c,), (r,)).unreachable == (("c", "r"),)


def test_matrix_keeps_route_metric_not_euclidean(monkeypatch):
    model = metric_model((box(0, 0, 4, 4),), ())
    c = CandidatePosition("c", (1, 1), "0", True)
    r = ProtectedRegion("r", "0", ((3, 1),), True, "A")
    class Result:
        length_m = 8.0
    monkeypatch.setattr("fire_planner.placement.distance.route", lambda *args: Result())
    assert build_distance_matrix(model, (c,), (r,)).entries[0].length_m == 8.0
