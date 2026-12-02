from itertools import pairwise

import pytest
from fire_planner.cad.diagnostics import CadFailure

from fixtures.geometry_factory import segment
from fire_planner.cad.diagnostics import CadFailure
from fire_planner.cad.scale_types import ScaleResolution, ScaleState
from fire_planner.geometry.doors import door_candidates
from fire_planner.geometry.raw_types import ReviewState
from fire_planner.geometry.rooms import metric_area, reconstruct_rooms
from fire_planner.geometry.walls import wall_candidates


def _walls(points):
    return wall_candidates([segment(a, b, str(i)) for i, (a, b) in enumerate(pairwise(points))],
                           min_length=0, max_gap=0, angle_tolerance_deg=1)


RECT = [(0, 0), (10, 0), (10, 5), (0, 5), (0, 0)]
OPEN = [(4.5, 0), *RECT[1:], (3.5, 0)]


def test_closed_rectangle():
    result = reconstruct_rooms(_walls(RECT), (), snap_tolerance=0)
    room, = result.rooms
    assert room.area_source_units == 50 and room.review_state is ReviewState.PROPOSED
    assert room.provenance_refs == ("0", "1", "2", "3")
    assert room.loop[0] == room.loop[-1] and not room.holes and not result.unresolved_loops
    assert result == reconstruct_rooms(reversed(_walls(RECT)), (), snap_tolerance=0)


def test_open_and_door_do_not_close():
    walls = _walls(OPEN)
    doors = door_candidates(walls, (), min_width=1, max_width=1)
    assert len(doors) == 1
    result = reconstruct_rooms(walls, doors, snap_tolerance=0)
    assert not result.rooms
    path, = result.unresolved_loops
    assert {path[0], path[-1]} == {OPEN[0], OPEN[-1]}
    assert result == reconstruct_rooms(walls, (), snap_tolerance=0)


def test_explicit_grid():
    result = reconstruct_rooms(_walls(OPEN), (), snap_tolerance=2)
    room, = result.rooms
    assert room.review_state is ReviewState.PROPOSED and not result.unresolved_loops
    assert max(y for _, y in room.loop) == 6 and "2" in room.provenance_refs


def test_shared_wall_and_corner_contact():
    spans = [segment(a, b, str(i)) for i, (a, b) in enumerate(pairwise(RECT))]
    spans += [segment((2, 0), (2, 5), "shared"), segment((10, 5), (12, 8), "corner")]
    walls = wall_candidates(spans, min_length=0, max_gap=0, angle_tolerance_deg=1)
    rooms = reconstruct_rooms(walls, (), snap_tolerance=0).rooms
    assert len(rooms) == 2
    assert all({"shared", "0", "2"} <= set(r.provenance_refs) and "corner" not in r.provenance_refs for r in rooms)


def test_island():
    walls = _walls(RECT) + _walls([(2, 1), (4, 1), (4, 3), (2, 3), (2, 1)])
    result = reconstruct_rooms(walls, (), snap_tolerance=0)
    room, = result.rooms
    hole, = room.holes
    assert hole[0] == hole[-1] and room.area_source_units == 46 and not result.unresolved_loops


def test_short_boundary_span_of_large_room_is_attributed():
    walls = _walls([(0, 0), (.0001, 0), (1e6, 0), (1e6, 1e6), (0, 1e6), (0, 0)])
    room, = reconstruct_rooms(walls, (), snap_tolerance=0).rooms
    assert room.provenance_refs == ("0", "1", "2", "3", "4")


def test_metric_area():
    scale = ScaleResolution(ScaleState.CONFIRMED, .001, (), ())
    room, = reconstruct_rooms(_walls(RECT), (), snap_tolerance=0, scale=scale).rooms
    assert room.area_source_units == 50 and metric_area(room, scale) == 50 * 1e-6


@pytest.mark.parametrize("state", [ScaleState.UNKNOWN, ScaleState.HINT, ScaleState.CONFLICT])
def test_unconfirmed(state):
    room, = reconstruct_rooms(_walls(RECT), (), snap_tolerance=0).rooms
    with pytest.raises(CadFailure) as error:
        metric_area(room, ScaleResolution(state, .001 if state is ScaleState.HINT else None, (), ()))
    assert error.value.code == "SCALE_NOT_CONFIRMED"


def test_invalid_inputs():
    with pytest.raises(CadFailure) as error:
        reconstruct_rooms([], [object()], snap_tolerance=0)
    assert error.value.code == "ROOM_PARAMETER_INVALID"
    for tol in (float("inf"), -1):
        with pytest.raises(CadFailure) as error:
            reconstruct_rooms([], (), snap_tolerance=tol)
        assert error.value.code == "ROOM_PARAMETER_INVALID"
