import pytest

from fire_planner.evaluation.annotations import AnnotationRegion, score_annotations
from fire_planner.cad.diagnostics import CadFailure


def region(*, reviewed=True, walls=(), rooms=()):
    return AnnotationRegion("annotation-v1", "r", "a" * 64, "page:1", (0, 0, 10, 10),
                            reviewed, "human" if reviewed else None, tuple(walls), (), tuple(rooms))


def test_identical_and_unreviewed():
    wall = (((0., 0.), (1., 0.)),)
    assert score_annotations(region(walls=wall), region(walls=wall),
                             wall_tolerance=.01, door_tolerance=.01, room_iou_threshold=.5).f1 == 1
    score = score_annotations(region(reviewed=False), region(reviewed=False),
                              wall_tolerance=.01, door_tolerance=.01, room_iou_threshold=.5)
    assert score.status == "NOT_RUN" and score.precision is None


def test_extra_and_missing_wall_counts():
    a = (((0., 0.), (1., 0.)), ((0., 1.), (1., 1.)))
    b = a[:1]
    score = score_annotations(region(walls=a), region(walls=b),
                              wall_tolerance=.01, door_tolerance=.01, room_iou_threshold=.5)
    assert (score.matched, score.false_positives, score.false_negatives) == (1, 1, 0)


def test_open_room_is_typed_failure():
    with pytest.raises(CadFailure, match="room loops"):
        region(rooms=(((0., 0.), (1., 0.), (1., 1.), (0., 1.)),))
