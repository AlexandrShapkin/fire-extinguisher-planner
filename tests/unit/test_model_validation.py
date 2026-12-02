from dataclasses import replace

import pytest

from fire_planner.cad.diagnostics import Diagnostic, Severity
from fire_planner.geometry.raw_types import ReviewState
from fire_planner.model.building import (
    BuildingModel, DoorModel, FloorModel, Readiness, RoomAttributes, RoomModel,
)
from fire_planner.model.validation import validate_model


def room(rid="A", x=0, y=0):
    shell = ((x, y), (x+2, y), (x+2, y+2), (x, y+2), (x, y))
    return RoomModel(rid, shell, (), 4, (), ReviewState.CONFIRMED,
                     RoomAttributes(("A",), "category", "office"))


def model(*rooms, doors=()):
    return BuildingModel("building-model-v1", 1, FloorModel("F1", 1, "confirmed"),
                         rooms, (), doors, (), Readiness(False, False, False), (), ("a"*64, "A"))


def codes(report):
    return [i.code for i in report.issues]


def test_unresolved_boundary_blocks_geometry():
    d = Diagnostic("UNRESOLVED_BOUNDARY", Severity.BLOCKING, "Open boundary", ("loop:1",))
    report = validate_model(replace(model(room()), diagnostics=(d,)))
    assert codes(report) == ["UNRESOLVED_BOUNDARY"] and not report.geometry_ready
    assert report.issues[0].related_object_ids == ("loop:1",)


def test_invalid_polygon_second_line_of_defence():
    # A directly constructed (e.g. imported) model may have bypassed review.
    bow = ((0, 0), (2, 2), (0, 2), (2, 0), (0, 0))
    report = validate_model(model(replace(room(), loop_m=bow)))
    assert codes(report) == ["INVALID_POLYGON"]
    assert not report.geometry_ready and not report.routing_ready and not report.normative_ready


@pytest.mark.parametrize(("offset", "expected"), [((1, 1), ["ROOM_OVERLAP_UNINTENDED"]), ((2, 0), [])])
def test_one_square_metre_overlap_vs_shared_edge(offset, expected):
    report = validate_model(model(room(), room("B", *offset)))
    assert codes(report) == expected
    assert report.geometry_ready is (not expected)


def test_positive_sub_nanometre_room_overlap_is_flagged():
    report = validate_model(model(room(), room("B", 2 - 1e-12, 0)))
    assert "ROOM_OVERLAP_UNINTENDED" in codes(report)


def test_door_on_hole_boundary_is_not_adjacent():
    shell = ((0, 0), (4, 0), (4, 4), (0, 4), (0, 0))
    hole = ((1, 1), (3, 1), (3, 3), (1, 3), (1, 1))
    r = RoomModel("A", shell, (hole,), 12, (), ReviewState.CONFIRMED,
                  RoomAttributes(("A",), "category", "office"))
    d = DoorModel("D", (1, 1.5), (1, 2.5), 1, None, None, True, ReviewState.CONFIRMED)
    report = validate_model(model(r, doors=(d,)))
    assert "DOOR_NOT_ADJACENT" in codes(report)


@pytest.mark.parametrize(("x", "valid"), [(1, False), (2, True)])
def test_both_gap_endpoints_require_two_rooms(x, valid):
    door = DoorModel("D", (x, 0.5), (x, 1.5), 1, None, None, True, ReviewState.CONFIRMED)
    report = validate_model(model(room(), room("B", 2), doors=(door,)))
    assert codes(report) == ([] if valid else ["DOOR_NOT_ADJACENT"])
    assert report.geometry_ready and report.routing_ready is valid and door.traversable


@pytest.mark.parametrize("missing", [{"fire_classes": ()}, {"category": None}, {"purpose": None}])
def test_missing_attributes_block_only_normative(missing):
    r = room()
    report = validate_model(model(replace(r, attributes=replace(r.attributes, **missing))))
    assert codes(report) == ["MISSING_ATTRIBUTE_NORMATIVE"]
    assert report.geometry_ready and report.routing_ready and not report.normative_ready


@pytest.mark.parametrize("k", [0, -1, float("nan"), float("inf")])
def test_invalid_metric_scale(k):
    m = model(room())
    report = validate_model(replace(m, floor=replace(m.floor, scale_metres_per_unit=k)))
    assert codes(report) == ["INCONSISTENT_UNITS"] and not report.geometry_ready


def test_implausibly_small_geometry():
    tiny = tuple((x*1e-6, y*1e-6) for x, y in room().loop_m)
    report = validate_model(model(replace(room(), loop_m=tiny, area_m2=4e-12)))
    assert codes(report) == ["INCONSISTENT_UNITS"] and not report.geometry_ready


@pytest.mark.parametrize(("rev", "status"), [(0, "confirmed"), (1, "proposed")])
def test_stale_revision(rev, status):
    m = model(room())
    report = validate_model(replace(m, revision=rev, floor=replace(m.floor, model_status=status)))
    assert codes(report) == ["STALE_REVISION"] and not report.geometry_ready


def test_issue_ids_and_order_repeat_independently_of_room_order():
    a = replace(room(), attributes=RoomAttributes())
    b = replace(room("B", 1, 1), attributes=RoomAttributes())
    m = model(b, a)
    report = validate_model(m)
    assert report == validate_model(m) == validate_model(model(a, b))
    keys = [(i.code, i.issue_id) for i in report.issues]
    assert len(set(keys)) == 3 and keys == sorted(keys)
