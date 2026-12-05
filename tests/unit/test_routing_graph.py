from dataclasses import replace
from math import sqrt

import pytest
from shapely import Polygon, box

from fire_planner.cad.diagnostics import CadFailure
from fire_planner.geometry.raw_types import ReviewState
from fire_planner.model.building import (
    BuildingModel, DoorModel, FloorModel, ObstacleModel, Readiness, RoomAttributes, RoomModel,
)
from fire_planner.routing.graph import Edge, Node, build_graph, domain_from_model, graph_from_edges


def door(ref="D", a=(4, 1.55), b=(4, 2.45), traversable=True):
    from math import dist
    return DoorModel(ref, a, b, dist(a, b), None, None, traversable, ReviewState.CONFIRMED)


def metric_model(polys=None, doors=None, obstacles=()):
    polys = polys if polys is not None else (box(0, 0, 4, 4), box(4, 0, 8, 4))
    rooms = tuple(RoomModel(str(i), tuple(p.exterior.coords), tuple(tuple(h.coords) for h in p.interiors),
                            p.area, ("synthetic",), ReviewState.CONFIRMED, RoomAttributes())
                  for i, p in enumerate(polys))
    return BuildingModel("building-model-v1", 1, FloorModel("floor", 1, "confirmed"), rooms, (),
                         (door(),) if doors is None else doors,
                         tuple(ObstacleModel(str(i), tuple(p.exterior.coords), p.area)
                               for i, p in enumerate(obstacles)),
                         Readiness(False, False, False), (), ("synthetic",))


def test_confirmed_portal_exact_two_way_edges():
    g = build_graph(metric_model())
    assert [(n.kind, n.point) for n in g.nodes] == [
        ("room", (2, 2)), ("room", (6, 2)), ("door", (4, 2))]
    assert g.edges == (Edge("0", "D", 2), Edge("D", "0", 2), Edge("1", "D", 2), Edge("D", "1", 2))
    assert (g.portals[0].room_from, g.portals[0].room_to) == ("0", "1")
    assert g.network.number_of_edges() == 2


@pytest.mark.parametrize("d", [door(traversable=False), replace(door(), review_state=ReviewState.REJECTED)])
def test_closed_or_unconfirmed_has_no_links(d):
    g = build_graph(metric_model(doors=(d,)))
    assert not g.edges and not g.portals[0].traversable
    assert [issue.code for issue in g.diagnostics] == ["PORTAL_NOT_TRAVERSABLE"]


def test_both_gap_endpoints_must_be_adjacent():
    g = build_graph(metric_model(doors=(door(b=(5, 2.45)),)))
    assert not g.edges and not g.portals[0].traversable
    assert {d.code for d in g.diagnostics} == {"PORTAL_NOT_ADJACENT", "PORTAL_NOT_TRAVERSABLE"}


def test_obstacle_removes_only_blocked_edge():
    g = build_graph(metric_model(obstacles=(box(2.5, 0, 3, 4),)))
    assert set(g.edges) == {Edge("D", "1", 2), Edge("1", "D", 2)}


def test_traversable_portal_without_room_link_is_incomplete():
    m = metric_model(obstacles=(box(1.5, 0, 2.5, 4),))
    g = build_graph(m)
    assert len(g.edges) == 2
    assert [d.code for d in g.diagnostics] == [
        "PORTAL_GRAPH_LINK_MISSING"
    ]


def test_hole_and_boundary_contact():
    shell, hole = box(0, 0, 5, 5), box(1, 1, 2, 2)
    domain = domain_from_model(metric_model((Polygon(shell.exterior, [hole.exterior]),), ()))
    assert not domain.contains_point((1.5, 1.5))
    assert not domain.contains_segment((0, 1.5), (3, 1.5))
    assert domain.contains_segment((0, 1), (3, 1))


def test_hole_boundary_door_is_not_a_portal():
    shell, hole = box(0, 0, 5, 5), box(1, 1, 2, 2)
    room = Polygon(shell.exterior, [hole.exterior])
    d = door(a=(1, 1.25), b=(1, 1.75))
    g = build_graph(metric_model((room, box(5, 0, 9, 5)), (d,)))
    assert not g.edges and not g.portals[0].traversable


def test_domain_does_not_buffer_wall_crossing():
    domain = domain_from_model(metric_model())
    assert not domain.contains_segment((1, 2), (7, 2))


def test_graph_from_edges_preserves_analytic_weights():
    g = graph_from_edges((Node("A", (0, 0), "room"), Node("B", (1, 1), "room")),
                         (Edge("A", "B", sqrt(2)),))
    assert g.network["B"]["A"]["weight"] == sqrt(2)


def test_unconfirmed_room_blocks_geometry():
    model = metric_model()
    room = replace(model.rooms[0], review_state=ReviewState.REJECTED)
    with pytest.raises(CadFailure, match="Confirmed metric"):
        build_graph(replace(model, rooms=(room,)))
