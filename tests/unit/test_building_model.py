import json
from dataclasses import replace

import pytest

from fire_planner.cad.diagnostics import CadFailure
from fire_planner.cad.scale_types import ScaleResolution, ScaleState
from fire_planner.geometry.candidates import identify_proposal
from fire_planner.geometry.doors import DoorCandidate
from fire_planner.geometry.raw_types import (
    Confidence, Provenance, RawSegment, ReviewState, RoomCandidate, SourceFormat,
)
from fire_planner.geometry.review import GeometryReview, ReviewDecision, ReviewAction, apply_review
from fire_planner.geometry.walls import WallCandidate
from fire_planner.model.building import build_building_model

SHA = "b" * 64
SCALE = ScaleResolution(ScaleState.CONFIRMED, 0.001, (), ())


def reviewed(*, hole=False, unresolved=(), confirm=True):
    shell = ((0, 0), (6000, 0), (6000, 4000), (0, 4000), (0, 0))
    inner = ((1000, 1000), (3000, 1000), (3000, 3000), (1000, 3000), (1000, 1000))
    # Deliberately wrong cached area: the model must measure its actual polygon.
    r = RoomCandidate(shell, 1, ("handle:1",), ReviewState.PROPOSED, (inner,) if hole else ())
    d = DoorCandidate((1000, 0), (2000, 0), 1000, (), ReviewState.PROPOSED)
    p = identify_proposal(rooms=(r,), doors=(d,), walls=(), obstacles=(),
                          unresolved_loops=unresolved, source_sha256=SHA, sheet_ref="A")
    decision = ReviewDecision("room", p.rooms[0].candidate_id, ReviewAction.CONFIRM)
    return apply_review(p, GeometryReview("geometry-review-v1", SHA, 0, (decision,) if confirm else ()))


@pytest.mark.parametrize(("hole", "expected"), [(False, 24.0), (True, 20.0)])
def test_metric_geometry_and_provenance(hole, expected):
    model = build_building_model(reviewed(hole=hole), scale=SCALE, source_sha256=SHA)
    room, = model.rooms
    assert room.loop_m == ((0, 0), (6, 0), (6, 4), (0, 4), (0, 0))
    assert room.holes_m == ((((1, 1), (3, 1), (3, 3), (1, 3), (1, 1)),) if hole else ())
    assert room.area_m2 == expected
    assert room.origin_ref == ("handle:1",)
    assert model.source_refs == (SHA, "A")
    door, = model.doors
    assert (door.gap_start_m, door.gap_end_m, door.width_m) == ((1, 0), (2, 0), 1)
    assert door.traversable is False and door.room_from is None and door.room_to is None
    assert json.loads(json.dumps(model.to_dict()))["schema_version"] == "building-model-v1"


@pytest.mark.parametrize(("state", "factor"), [(ScaleState.UNKNOWN, None), (ScaleState.HINT, 0.001),
                                               (ScaleState.CONFLICT, None)])
def test_unconfirmed_scale_rejected(state, factor):
    with pytest.raises(CadFailure) as exc:
        build_building_model(reviewed(), scale=ScaleResolution(state, factor, (), ()), source_sha256=SHA)
    assert exc.value.code == "SCALE_NOT_CONFIRMED"


def test_zero_revision_rejected():
    with pytest.raises(CadFailure) as exc:
        build_building_model(replace(reviewed(), revision=0), scale=SCALE, source_sha256=SHA)
    assert exc.value.code == "MODEL_REVISION_INVALID"


def test_proposed_room_is_not_a_fact():
    with pytest.raises(CadFailure) as exc:
        build_building_model(reviewed(confirm=False), scale=SCALE, source_sha256=SHA)
    assert exc.value.code == "MODEL_GEOMETRY_UNCONFIRMED"


def test_open_loop_survives_conversion_as_blocker():
    model = build_building_model(reviewed(unresolved=(((0, 0), (100, 0)),)), scale=SCALE, source_sha256=SHA)
    diag, = model.diagnostics
    assert diag.code == "UNRESOLVED_BOUNDARY" and diag.entity_refs == ("F1:unresolved:0",)


def test_confirmed_wall_spans_keep_gap_and_obstacle_bbox_becomes_metric():
    prov = Provenance(SourceFormat.DXF, SHA, "A", "1", None, (), "test", Confidence.EXACT)
    span1 = RawSegment((0, 0), (1000, 0), prov)
    span2 = RawSegment((2000, 0), (3000, 0), prov)
    wall = WallCandidate(replace(span1, end=span2.end), (span1, span2), "line", ("1",), ReviewState.PROPOSED)
    p = identify_proposal(rooms=(), doors=(), walls=(wall,), obstacles=((100, 500, 2100, 3500),),
                          unresolved_loops=(), source_sha256=SHA, sheet_ref="A")
    decisions = tuple(ReviewDecision(k, item.candidate_id, ReviewAction.CONFIRM)
                      for k, item in (("wall", p.walls[0]), ("obstacle", p.obstacles[0])))
    reviewed_geometry = apply_review(p, GeometryReview("geometry-review-v1", SHA, 0, decisions))
    model = build_building_model(reviewed_geometry, scale=SCALE, source_sha256=SHA)
    assert [(w.start_m, w.end_m) for w in model.walls] == [((0, 0), (1, 0)), ((2, 0), (3, 0))]
    o, = model.obstacles
    assert o.loop_m == ((0.1, 0.5), (2.1, 0.5), (2.1, 3.5), (0.1, 3.5), (0.1, 0.5))
    assert o.area_m2 == 6


def test_polygonal_obstacle_candidate_is_preserved_without_bbox_substitution():
    from fire_planner.geometry.candidates import ObstacleCandidate
    loop = ((1000, 1000), (4000, 1000), (2500, 3000), (1000, 1000))
    p = identify_proposal(rooms=(), doors=(), walls=(), obstacles=(ObstacleCandidate(loop, ("o",)),),
                          unresolved_loops=(), source_sha256=SHA, sheet_ref="A")
    decisions = (ReviewDecision("obstacle", p.obstacles[0].candidate_id, ReviewAction.CONFIRM),)
    reviewed_geometry = apply_review(p, GeometryReview("geometry-review-v1", SHA, 0, decisions))
    model = build_building_model(reviewed_geometry, scale=SCALE, source_sha256=SHA)
    o, = model.obstacles
    assert o.loop_m == ((1, 1), (4, 1), (2.5, 3), (1, 1))
    assert o.area_m2 == 3.0
