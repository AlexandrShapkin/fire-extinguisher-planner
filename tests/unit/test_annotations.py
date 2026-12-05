import pytest

from fire_planner.evaluation.annotations import AnnotationRegion, _from_dict, dump_annotation, load_annotation, score_annotations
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


def test_identity_and_thresholds_are_rejected():
    with pytest.raises(CadFailure, match="identity"):
        score_annotations(region(), AnnotationRegion("annotation-v1", "other", "a" * 64, "page:1",
                             (0, 0, 10, 10), True, "human", (), (), ()),
                         wall_tolerance=0, door_tolerance=0, room_iou_threshold=.5)
    with pytest.raises(CadFailure, match="non-negative"):
        score_annotations(region(), region(), wall_tolerance=-1, door_tolerance=0, room_iou_threshold=.5)
    with pytest.raises(CadFailure, match="between 0 and 1"):
        score_annotations(region(), region(), wall_tolerance=0, door_tolerance=0, room_iou_threshold=2)


def test_legacy_annotation_is_unreviewed_and_disjoint_rooms_do_not_match():
    data = region(reviewed=False).to_dict()
    data.pop("coordinate_frame")
    legacy = _from_dict(data)
    assert legacy.coordinate_frame == "legacy-unknown"
    assert score_annotations(legacy, legacy, wall_tolerance=0, door_tolerance=0,
                             room_iou_threshold=.5).status == "NOT_RUN"
    a = region(rooms=(((0., 0.), (1., 0.), (1., 1.), (0., 1.), (0., 0.)),))
    b = region(rooms=(((2., 2.), (3., 2.), (3., 3.), (2., 3.), (2., 2.)),))
    score = score_annotations(a, b, wall_tolerance=0, door_tolerance=0, room_iou_threshold=0)
    assert score.room_matched == 0 and score.room_mean_matching_error == 0


def test_coordinate_frame_public_roundtrip(tmp_path):
    original = region(reviewed=False)
    original = AnnotationRegion(original.schema_version, original.region_id, original.source_sha256,
                                original.page_or_layout, original.bbox, original.reviewed, original.reviewer,
                                original.walls, original.doors, original.rooms, coordinate_frame="pdf-y-down")
    path = tmp_path / "annotation.json"
    dump_annotation(original, path)
    loaded = load_annotation(path)
    assert loaded.coordinate_frame == "pdf-y-down"
    assert loaded.to_dict()["coordinate_frame"] == "pdf-y-down"
