import pytest

from fire_planner.cad.diagnostics import CadFailure
from fire_planner.cad.probe import SourceFormat
from fire_planner.geometry.raw_types import (
    Confidence, Provenance, RawArc, RawBoundaryLoop, RawPolyline, RawSegment,
    RawTextAnchor,
)
from fire_planner.geometry.semantics import SymbolThreshold, classify_primitives


SHA = "a" * 64


def provenance(*, layer=None, block_path=(), entity="e"):
    return Provenance(SourceFormat.DXF, SHA, "Model", entity, layer, (),
                      "unit-test", Confidence.EXACT, block_path)


def segment(start, end, **kwargs):
    return RawSegment(start, end, provenance(**kwargs))


def fixture():
    return (
        segment((0, 0), (600, 0)),
        segment((0, 0), (10, 0), layer="FURN"),
        segment((0, 0), (600, 0), layer="DIM"),
        RawPolyline(((0, 0), (300, 0), (300, 300)), False,
                    provenance(block_path=("SOFA",))),
        RawArc((100, 100), 400, 0, 90, provenance()),
        RawTextAnchor((10, 10, 20, 20), "label", provenance()),
        RawBoundaryLoop(((0, 0), (100, 0), (100, 100), (0, 0)), True, provenance()),
    )


def test_classifies_every_fixture_primitive_once():
    result = classify_primitives(fixture(), layer_hints={"DIM": "annotation", "FURN": "symbol"},
                                 symbol_max_size=500)
    assert {key: len(getattr(result, key)) for key in
            ("structural", "fills", "annotation", "symbols", "unknown")} == {
                "structural": 2, "fills": 1, "annotation": 2, "symbols": 2, "unknown": 0}
    assert sum(len(getattr(result, key)) for key in
               ("structural", "fills", "annotation", "symbols", "unknown")) == len(fixture())


def test_lost_primitive_guard_and_determinism():
    cases = [
        (segment((0, 0), (1, 0)),),
        (segment((0, 0), (1000, 0)), RawArc((0, 0), 2, 0, 90, provenance())),
        fixture()[:3],
    ]
    for primitives in cases:
        first = classify_primitives(primitives)
        second = classify_primitives(primitives)
        assert sum(len(getattr(first, key)) for key in
                   ("structural", "fills", "annotation", "symbols", "unknown")) == len(primitives)
        assert first == second


def test_hinted_structural_is_not_a_wall_or_room_claim():
    result = classify_primitives((segment((0, 0), (1, 0), layer="WALL"),),
                                 layer_hints={"WALL": "structural"})
    assert result.structural
    assert not hasattr(result, "walls") and not hasattr(result, "rooms")


def test_short_unhinted_line_is_unknown_with_warning():
    result = classify_primitives((segment((0, 0), (1, 0)),))
    assert result.unknown
    assert any(item.code == "SEMANTICS_UNKNOWN" for item in result.diagnostics)


def test_invalid_hint_is_typed_failure():
    with pytest.raises(CadFailure) as error:
        classify_primitives((), layer_hints={"X": "wall"})
    assert error.value.code == "SEMANTICS_INVALID"


def test_symbol_size_boundary_is_structural_and_below_is_unknown():
    assert classify_primitives((segment((0, 0), (500, 0)),), symbol_max_size=500).structural
    assert classify_primitives((segment((0, 0), (499.9, 0)),), symbol_max_size=500).unknown


def test_relative_threshold_preserves_long_geometry_and_classifies_symbol():
    line = segment((0, 0), (6000, 0))
    symbol = RawPolyline(((0, 0), (50, 0), (50, 50)), False,
                         provenance(block_path=("SYMBOL",)))
    relative = classify_primitives((line, symbol),
                                   threshold=SymbolThreshold("relative", 0.01),
                                   reference_diagonal=10000)
    absolute = classify_primitives((segment((0, 0), (400, 0)), symbol),
                                   threshold=SymbolThreshold("absolute", 500))
    assert relative.structural == (line,) and relative.symbols == (symbol,)
    assert absolute.unknown and absolute.symbols == (symbol,)


def test_relative_threshold_requires_reference_and_valid_fraction():
    with pytest.raises(CadFailure) as error:
        classify_primitives((), threshold=SymbolThreshold("relative", 0.01))
    assert error.value.code == "SEMANTICS_REFERENCE_REQUIRED"
    with pytest.raises(CadFailure):
        SymbolThreshold("relative", 0.6)
