from math import dist, sqrt

import pytest
from shapely import LineString, Polygon, box

from fire_planner.routing.detour import detour_path, visibility_graph


def path_length(path):
    return sum(dist(a, b) for a, b in zip(path, path[1:]))


def test_detour_around_rectangular_obstacle():
    room, obstacle = box(0, 0, 10, 4), box(4, 0, 6, 2)
    path = detour_path((2, 1), (8, 1), room_polygon=room, obstacles=(obstacle,))
    assert path is not None
    # The two upper corners give 2*sqrt(5)+2 = 6.47213595499958 m.
    assert path_length(path) == pytest.approx(2 * sqrt(5) + 2)
    assert all(room.covers(LineString((a, b)))
               for a, b in zip(path, path[1:]))


def test_detour_through_a_gap():
    room, wall = box(0, 0, 10, 4), box(4.9, 0, 5.1, 3)
    path = detour_path((2, 2), (8, 2), room_polygon=room, obstacles=(wall,))
    assert path is not None
    # The thin polygon has 0.2 m width, so the exact length includes its top
    # edge: 2*sqrt(2.9²+1²)+0.2 = 6.335144660071187 m.
    expected = 2 * sqrt(2.9**2 + 1**2) + 0.2
    assert path_length(path) == pytest.approx(expected)
    assert path_length(path) > 6


def test_polygon_hole_is_not_traversable():
    room = Polygon(box(0, 0, 10, 4).exterior, [box(4, 0, 6, 4).exterior])
    assert detour_path((2, 2), (8, 2), room_polygon=room, obstacles=()) is None


def test_narrow_passage_and_zero_width_passage():
    room = box(0, 0, 10, 4)
    assert detour_path((2, 2), (8, 2), room_polygon=room,
                       obstacles=(box(4, 0, 6, 3.4),)) is not None
    assert detour_path((2, 2), (8, 2), room_polygon=room,
                       obstacles=(box(4, 0, 6, 4),)) is None


def test_detour_is_deterministic():
    room, obstacle = box(0, 0, 10, 4), box(4, 0, 6, 2)
    first = detour_path((2, 1), (8, 1), room_polygon=room, obstacles=(obstacle,))
    second = detour_path((2, 1), (8, 1), room_polygon=room, obstacles=(obstacle,))
    assert first == second
    assert path_length(first) == pytest.approx(2 * sqrt(5) + 2)


def test_visibility_graph_keeps_isolated_endpoints_as_integer_nodes():
    graph = visibility_graph(box(0, 0, 1, 1), (), ((0.5, 0.5), (2, 2)))
    assert set(graph.nodes) == {0, 1}
