from shapely import box
from fire_planner.placement import sample_candidates, protected_regions
from test_routing_graph import metric_model


def test_sampling_is_deterministic_and_respects_margin_and_obstacle():
    model = metric_model((box(0, 0, 6, 6),), (), (box(2.5, 2.5, 3.5, 3.5),))
    a = sample_candidates(model, spacing_m=1, margin_m=1)
    assert a == sample_candidates(model, spacing_m=1, margin_m=1)
    assert all(1 < c.point_m[0] < 5 and 1 < c.point_m[1] < 5 for c in a)
    assert all(c.admissible for c in a
               if not (2.5 <= c.point_m[0] <= 3.5 and 2.5 <= c.point_m[1] <= 3.5))
    assert any(not c.admissible for c in a)


def test_empty_room_has_explicit_constraint():
    model = metric_model((box(0, 0, 1, 1),))
    candidates = sample_candidates(model, spacing_m=2, margin_m=1)
    assert candidates and candidates[0].constraints == ("ROOM_NO_ADMISSIBLE_AREA",)
    assert candidates[0].admissible is False
