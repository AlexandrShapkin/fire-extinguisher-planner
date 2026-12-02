import pytest
from fire_planner.cad.diagnostics import CadFailure

from fixtures.geometry_factory import segment
from fire_planner.geometry.doors import door_candidates
from fire_planner.geometry.raw_types import ReviewState
from fire_planner.geometry.walls import wall_candidates


def doors(lines, hints=(), low=80, high=120):
    walls = wall_candidates(lines, min_length=0, max_gap=0, angle_tolerance_deg=1)
    return door_candidates(walls, hints, min_width=low, max_width=high)


def test_gap_and_hints():
    lines = [segment((0, 0), (100, 0), "L"), segment((300, 0), (200, 0), "R")]
    hints = [segment((3, 5), (4, 5), path=("ДВЕРЬ",)), segment((3, 5), (4, 5), path=("Door",), sheet="wrong")]
    d, = doors(lines, hints)
    assert (d.gap_start, d.gap_end, d.width) == ((100, 0), (200, 0), 100)
    assert d.review_state is ReviewState.PROPOSED
    assert set(d.evidence) == {"entity:L", "entity:R", "block_hint:ДВЕРЬ"}
    assert doors(lines, hints) == doors(reversed(lines), hints)


def test_reporting_window():
    lines = [segment((0, 0), (100, 0)), segment((400, 0), (500, 0), "R")]
    d, = doors(lines, low=320, high=400)
    assert d.width == 300 and d.review_state is ReviewState.REJECTED and "out_of_range" in d.evidence
    oversized, = doors(lines)
    assert oversized.width == 300 and oversized.review_state is ReviewState.REJECTED
    assert "out_of_range" in oversized.evidence


def test_merged_wall_does_not_hide_opening():
    lines = [segment((0, 0), (10, 0), "L"), segment((15, 0), (20, 0), "R")]
    walls = wall_candidates(lines, min_length=0, max_gap=10, angle_tolerance_deg=1)
    assert len(walls) == 1
    door, = door_candidates(walls, (), min_width=5, max_width=5)
    assert door.width == 5 and door.review_state is ReviewState.PROPOSED


def test_no_gap_or_wall_evidence():
    a = segment((0, 0), (100, 0))
    assert not doors([], [segment((3, 5), (4, 5), path=("Door",))])
    assert not doors([a, segment((100, 0), (200, 0))])
    assert not doors([a, segment((200, 1), (300, 1))])
    assert not doors([a, segment((200, 0), (300, 0), ref=None)])


def test_intervening_wall_is_not_a_gap():
    lines = [segment((x, 0), (x+10, 0), str(x)) for x in (0, 20, 40)]
    assert [d.width for d in doors(lines, low=1)] == [10, 10]


@pytest.mark.parametrize("low,high", [(0, 10), (10, 2), (1, float("inf"))])
def test_invalid_range(low, high):
    with pytest.raises(CadFailure) as error:
        doors([], low=low, high=high)
    assert error.value.code == "DOOR_PARAMETER_INVALID"
