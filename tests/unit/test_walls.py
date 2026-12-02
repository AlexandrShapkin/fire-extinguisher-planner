import pytest
from fire_planner.cad.diagnostics import CadFailure

from fixtures.geometry_factory import segment
from fire_planner.geometry.raw_types import RawBoundaryLoop, RawPolyline, ReviewState
from fire_planner.geometry.walls import wall_candidates


def walls(lines, **params):
    return wall_candidates(lines, **(dict(min_length=0, max_gap=10, angle_tolerance_deg=1) | params))


@pytest.mark.parametrize("next_start,count", [(105, 1), (100, 1), (90, 1), (120, 2)])
def test_collinear_union(next_start, count):
    lines = [segment((0, 0), (100, 0), "L", layer="a"), segment((200, 0), (next_start, 0), "R", layer="b")]
    result = walls(lines)
    assert len(result) == count
    assert result == walls(reversed(lines))
    if count == 1:
        w, = result
        assert w.spans == tuple(lines)
        assert (w.segment.start, w.segment.end) == ((0, 0), (200, 0))
        assert {"entities:2", "entity:L", "entity:R", "layer:a", "layer:b"} <= set(w.evidence)
        assert w.review_state is ReviewState.PROPOSED


def test_filled_not_merged_with_line():
    line = segment((0, 0), (100, 0))
    boundary = RawBoundaryLoop(((0, 0), (100, 0), (0, 100), (0, 0)), True, line.provenance)
    assert [w.kind for w in walls([boundary, line])] == ["filled"]*3+["line"]


def test_bulge_and_short_edges():
    p = RawPolyline(((0, 0), (100, 0), (0, 5)), True, segment((0, 0), (1, 0)).provenance, (1, 0, 0))
    assert len(walls([p])) == 2  # includes the closing straight edge
    w, = walls([p], min_length=6)
    assert (w.segment.start, w.segment.end) == ((0, 5), (100, 0))


def test_perpendicular_offset_and_sheet_isolation():
    a = segment((0, 0), (100, 0))
    assert len(walls([a, segment((0, 5), (100, 5))])) == 2
    assert len(walls([a, segment((0, 11), (100, 11))])) == 2
    assert len(walls([a, segment((100, 0), (200, 0), sheet="other")])) == 2


@pytest.mark.parametrize("params", [dict(min_length=-1), dict(max_gap=float("nan")), dict(max_gap=-1),
                                     dict(angle_tolerance_deg=0), dict(angle_tolerance_deg=90)])
def test_invalid(params):
    with pytest.raises(CadFailure) as error:
        walls([], **params)
    assert error.value.code == "WALL_PARAMETER_INVALID"
