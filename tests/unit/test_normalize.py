import pytest

from fire_planner.cad.diagnostics import CadFailure
from fire_planner.cad.probe import SourceFormat
from fire_planner.geometry.raw_types import *
from fire_planner.geometry.normalize import normalize_primitives

P = Provenance(SourceFormat.DXF, "b" * 64, "S", None, None, (), "test", Confidence.EXACT)


@pytest.mark.parametrize("scale", [(-1, 1), (1, 2)])
def test_bulge_transform_rejected(scale):
    poly = RawPolyline(((0, 0), (1, 0)), False, P, (1, 0))
    with pytest.raises(CadFailure) as error:
        normalize_primitives((poly,), transform=Transform.scale(*scale))
    assert error.value.code == "NORMALIZE_UNSUPPORTED_BULGE"


def test_normalization_and_circular_rules():
    circle = RawCircle((1, 1), 2, P)
    out = normalize_primitives((circle,), transform=Transform.scale(3, 3))
    assert out[0].center == (3, 3) and out[0].radius == 6
    assert normalize_primitives((circle,), transform=Transform.identity()) == (circle,)
    with pytest.raises(CadFailure) as error:
        normalize_primitives((circle,), transform=Transform.scale(2, 3))
    assert error.value.code == "NORMALIZE_UNSUPPORTED_CIRCULAR"
    with pytest.raises(CadFailure) as error:
        normalize_primitives((circle,), transform=Transform.scale(-1, 1))
    assert error.value.code == "NORMALIZE_UNSUPPORTED_CIRCULAR"


def test_polyline_reflection_and_text_bbox():
    line = RawPolyline(((0, 0), (1, 0), (1, 1)), False, P)
    out = normalize_primitives((line,), transform=Transform.scale(-1, 1))[0]
    assert len(out.points) == 3 and out.points == ((0.0, 0.0), (-1.0, 0.0), (-1.0, 1.0))
    text = RawTextAnchor((0, 0, 2, 1), "", P)
    assert normalize_primitives((text,), transform=Transform.translate(10, 20))[0].bbox == (10, 20, 12, 21)


def test_normalization_chain_appends():
    translate, scale = Transform.translate(10, 2), Transform.scale(2, 3)
    original = RawSegment((0, 0), (1, 0), P)
    first = normalize_primitives((original,), transform=translate)
    final, = normalize_primitives(first, transform=scale)
    assert final.provenance.transform_chain == (translate, scale)
    assert final.end == scale.compose(translate).apply(original.end)
