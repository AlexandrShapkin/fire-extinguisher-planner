"""Focused contract tests for raw geometry values."""
import json
import pytest

from fire_planner.cad.diagnostics import CadFailure, Diagnostic, Severity
from fire_planner.cad.probe import SourceFormat
from fire_planner.geometry.raw_types import *


SHA = "a" * 64
P = Provenance(SourceFormat.DXF, SHA, "S1", "E1", "0", (), "parser.v1", Confidence.EXACT)


def test_transform_composition_and_identity():
    t = Transform.translate(10, 20).compose(Transform.rotate(0).compose(Transform.scale(2, 2)))
    assert t.apply((1, 1)) == (12, 22)
    assert Transform.identity().is_identity


def test_validation_and_frozen_values():
    with pytest.raises(CadFailure) as error:
        RawSegment((0, 0), (0, 0), P)
    assert error.value.code == "RAW_SEGMENT_ZERO_LENGTH"
    with pytest.raises(CadFailure):
        RawCircle((float("nan"), 0), 1, P)
    with pytest.raises(CadFailure):
        RawCircle((0, 0), 0, P)
    with pytest.raises(CadFailure):
        RawPolyline(((0, 0), (1, 0)), False, P, (1,))
    with pytest.raises(CadFailure) as error:
        RawBoundaryLoop(((0, 0), (1, 0), (1, 1)), True, P)
    assert error.value.code == "RAW_BOUNDARY_OPEN"
    with pytest.raises(CadFailure):
        RawFlattenedCurve(((0, 0), (1, 0)), None, P)
    with pytest.raises(CadFailure):
        RawSegment((0, 0), (1, 0), None)
    with pytest.raises(CadFailure) as error:
        Transform.scale(0, 1)
    assert error.value.code == "TRANSFORM_DEGENERATE"
    with pytest.raises(Exception):
        RawSegment((True, 0), (1, 0), P)
    with pytest.raises(AttributeError):
        P.sheet_ref = "x"


def test_json_and_deterministic_sorting():
    circle = RawCircle((2, 3), 4, Provenance(SourceFormat.DXF, SHA, "S1", None, None,
                                               (Transform.translate(1, 2), Transform.scale(2, 2)),
                                               "parser.v1", Confidence.DERIVED))
    segment = RawSegment((9, 0), (10, 0), P)
    expected = {"kind": "circle", "center": [2.0, 3.0], "radius": 4.0,
                "provenance": {"source_format": "dxf", "source_sha256": SHA, "sheet_ref": "S1",
                "entity_ref": None, "layer": None, "transform_chain": [[1, 0, 0, 1, 0, 0]] if False else [[1, 0, 0, 1, 0, 0]],
                "extraction_method": "parser.v1", "confidence": "derived", "block_path": []}}
    # Literal independent shape, with the actual chain values.
    expected["provenance"]["transform_chain"] = [[1, 0, 0, 1, 1, 2], [2, 0, 0, 2, 0, 0]]
    assert circle.to_dict() == expected
    assert json.loads(json.dumps(ExtractionResult((segment, circle), (), (
        Diagnostic("Z_CODE", Severity.INFO, "z"),
        Diagnostic("A_CODE", Severity.WARNING, "a"),
    )).to_dict()))["diagnostics"][0]["code"] == "A_CODE"


def _room(loop, area=1.0):
    return RoomCandidate(loop, area, ("ref",), ReviewState.PROPOSED)


def test_open_two_point_unresolved_path_is_accepted_and_preserved():
    result = RoomReconstructionResult((), (((2, 3), (4, 5)),), ())
    assert result.to_dict()["unresolved_loops"] == [[[2.0, 3.0], [4.0, 5.0]]]


def test_open_three_point_unresolved_path_is_accepted():
    result = RoomReconstructionResult((), (((2, 3), (4, 5), (6, 7)),), ())
    assert result.unresolved_loops == (((2.0, 3.0), (4.0, 5.0), (6.0, 7.0)),)


def test_one_point_unresolved_path_is_rejected():
    with pytest.raises(CadFailure):
        RoomReconstructionResult((), (((1, 2),),), ())


def test_non_finite_unresolved_point_is_rejected():
    with pytest.raises(CadFailure):
        RoomReconstructionResult((), (((1, float("inf")), (2, 3)),), ())


def test_room_reconstruction_sorting_is_deterministic():
    rooms = (
        _room(((2, 0), (2, 2), (0, 2), (2, 0)), 2),
        _room(((1, 0), (1, 1), (0, 1), (1, 0)), 1),
    )
    unresolved = (((3, 0), (4, 0)), ((1, 0), (2, 0)))
    assert RoomReconstructionResult(rooms, unresolved, ()) == RoomReconstructionResult(
        tuple(reversed(rooms)), tuple(reversed(unresolved)), ()
    )


def test_room_loop_must_be_closed():
    with pytest.raises(CadFailure, match="must be closed"):
        _room(((0, 0), (1, 0), (1, 1)))
