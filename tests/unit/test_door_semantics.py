import pytest

from fire_planner.cad.probe import SourceFormat
from fire_planner.geometry.doors import DoorCandidate
from fire_planner.geometry.door_semantics import DoorKind, classify_door_candidates
from fire_planner.geometry.raw_types import (
    Confidence, Provenance, RawArc, RawSegment, ReviewState,
)


SHA = "c" * 64


def provenance(*, layer=None, block_path=()):
    return Provenance(SourceFormat.DXF, SHA, "Model", None, layer, (),
                      "unit-test", Confidence.EXACT, block_path)


def gap(width=1.0):
    return DoorCandidate((0, 0), (width, 0), width, (), ReviewState.PROPOSED)


def test_arc_and_leaf_geometry_propose_doors():
    arc = RawArc((0, 0), 1, 0, 90, provenance())
    leaf = RawSegment((1, 0), (1, 1), provenance())
    results = classify_door_candidates((gap(),), (arc, leaf))
    assert results[0].kind is DoorKind.DOOR
    assert {"swing_arc", "leaf_segment"} <= set(results[0].evidence)


def test_block_name_alone_is_unknown():
    result = classify_door_candidates((gap(),), (
        RawSegment((10, 10), (11, 10), provenance(block_path=("DOOR",))),))
    assert result[0].kind is DoorKind.UNKNOWN
    assert "name_hint" in result[0].evidence


def test_window_hint_is_opening_without_leaf():
    result = classify_door_candidates((gap(),), (
        RawSegment((10, 10), (11, 10), provenance(layer="WINDOWS")),),
        layer_hints={"WINDOWS": "window"})
    assert result[0].kind is DoorKind.OPENING
    assert "window_hint" in result[0].evidence


def test_rejected_candidate_is_not_dropped():
    candidate = DoorCandidate((0, 0), (2, 0), 2.0, ("out_of_range",), ReviewState.REJECTED)
    assert classify_door_candidates((candidate,), (),)[0].gap == candidate


def test_arc_tolerance_boundary_and_proposed_determinism():
    candidate = gap(2.0)
    # Arc bbox reaches the endpoint exactly at tolerance = .1 * width.
    arc = RawArc((0.2, 0), 0.1, 0, 90, provenance())
    first = classify_door_candidates((candidate,), (arc,))
    second = classify_door_candidates((candidate,), (arc,))
    assert first == second
    assert first[0].kind is DoorKind.DOOR
    assert all(item.review_state is ReviewState.PROPOSED for item in first)
