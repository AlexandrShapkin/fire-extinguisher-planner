import pytest
from fire_planner.cad.diagnostics import CadFailure
from fire_planner.cad.probe import SourceFormat
from fire_planner.geometry.plan_selection import propose_plan_regions
from fire_planner.geometry.raw_types import Confidence, Provenance, RawSegment, RawTextAnchor, SourceId


def test_clusters_geometry_only_and_labels():
    source = SourceId(SourceFormat.DXF, "a" * 64, "Model")
    p = Provenance(SourceFormat.DXF, "a" * 64, "Model", None, None, (), "test", Confidence.EXACT)
    values = (RawSegment((0, 0), (1, 1), p), RawSegment((10, 10), (11, 11), p),
              RawTextAnchor((100, 100, 101, 101), "floor 99", p))
    result = propose_plan_regions(primitives=values, source=source, cluster_gap=0, floor_labels={"Model": "этаж 2"})
    assert [r.bbox for r in result] == [(0.0, 0.0, 1.0, 1.0), (10.0, 10.0, 11.0, 11.0)]
    assert all(r.floor_label == "этаж 2" for r in result)
    assert propose_plan_regions(primitives=values, source=source, cluster_gap=20)[0].bbox == (0.0, 0.0, 11.0, 11.0)


def test_empty_and_invalid():
    source = SourceId(SourceFormat.DXF, "b" * 64, "Model")
    assert propose_plan_regions(primitives=(), source=source, cluster_gap=0) == ()
    with pytest.raises(CadFailure) as error:
        propose_plan_regions(primitives=(), source=source, cluster_gap=0, sheet_kind="bad")
    assert error.value.code == "PLAN_KIND_INVALID"
    with pytest.raises(CadFailure) as error:
        propose_plan_regions(primitives=(), source=source, cluster_gap=-1)
    assert error.value.code == "PLAN_CLUSTER_GAP_INVALID"
