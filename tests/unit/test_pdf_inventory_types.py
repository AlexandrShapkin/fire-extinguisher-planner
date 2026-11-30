from dataclasses import FrozenInstanceError
import pytest

from fire_planner.pdf.inventory_types import PageContentKind, PdfInventory, classify_content


@pytest.mark.parametrize("counts,expected", [
    ((3,0,2), PageContentKind.VECTOR),
    ((0,1,0), PageContentKind.RASTER),
    ((0,1,15), PageContentKind.RASTER),
    ((2,1,10), PageContentKind.MIXED),
    ((0,0,15), PageContentKind.TEXT_ONLY),
    ((0,0,0), PageContentKind.EMPTY),
])
def test_content(counts, expected):
    assert classify_content(*counts) is expected


def test_invariants():
    with pytest.raises(ValueError):
        classify_content(-1, 0, 0)
    with pytest.raises(FrozenInstanceError):
        PdfInventory(()).scale_confirmed = True
