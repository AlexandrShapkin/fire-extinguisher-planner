import pytest

from fire_planner.cad.diagnostics import CadFailure
from fire_planner.cad.probe import SourceFormat
from fire_planner.geometry.plan_selection import PlanRegion
from fire_planner.geometry.raw_types import Confidence, Provenance, RawSegment, ReviewState
from fire_planner.geometry.region_scope import scope_primitives


SHA = "b" * 64


def seg(a, b):
    return RawSegment(a, b, Provenance(SourceFormat.DXF, SHA, "Model", None, None, (),
                                       "unit-test", Confidence.EXACT))


def region(ref, box):
    return PlanRegion(ref, box, "modelspace", (), None, ReviewState.PROPOSED)


def test_union_scope_counts_omissions_and_preserves_order():
    primitives = (seg((1, 1), (2, 2)), seg((9, 1), (11, 1)), seg((50, 50), (51, 51)))
    result = scope_primitives(primitives, regions=(region("a", (0, 0, 10, 10)),
                                                   region("b", (10, 0, 20, 10))))
    assert result.in_scope == (primitives[0], primitives[1])
    assert result.out_of_scope == (primitives[2],)
    assert [(item.kind, item.count) for item in result.omissions] == [("OUTSIDE PLAN REGION", 1)]


def test_boundary_touch_is_excluded_when_requested():
    primitive = seg((10, 2), (12, 2))
    assert scope_primitives((primitive,), regions=(region("a", (0, 0, 10, 10)),),
                            include_boundary=False).out_of_scope == (primitive,)


def test_empty_regions_fail():
    with pytest.raises(CadFailure) as error:
        scope_primitives((), regions=())
    assert error.value.code == "SCOPE_NO_REGION"


def test_order_and_determinism():
    primitives = (seg((5, 5), (6, 6)), seg((1, 1), (2, 2)))
    first = scope_primitives(primitives, regions=(region("a", (0, 0, 10, 10)),))
    second = scope_primitives(primitives, regions=(region("a", (0, 0, 10, 10)),))
    assert first.in_scope == primitives
    assert first == second


def test_second_region_contributes_to_union():
    primitive = seg((21, 21), (22, 22))
    result = scope_primitives((primitive,), regions=(
        region("first", (0, 0, 10, 10)), region("second", (20, 20, 30, 30))))
    assert result.in_scope == (primitive,)
