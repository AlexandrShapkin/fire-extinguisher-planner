import pytest
from fire_planner.cad.diagnostics import CadFailure
from fire_planner.placement import *


def setup_sets(missing=False):
    regs = tuple(ProtectedRegion(x, "r", ((0, 0),), True, "A") for x in ("a", "b", "c"))
    cs = tuple(CandidatePosition(x, (0, 0), "r", True) for x in ("X", "Y"))
    sets = {"X": {"a"} if missing else {"a", "b"}, "Y": {"b"} if missing else {"b", "c"}}
    entries = tuple(DistanceEntry(c.candidate_id, r.region_id, 1 if r.region_id in sets[c.candidate_id] else 99)
                    for c in cs for r in regs)
    cov = coverage_matrix(DistanceMatrix(entries, ()), regs, DeviceProfile("p", "e", 2, 1.5, frozenset({"A"}), "1A"))
    return regs, cs, cov


def test_exact_reference_and_infeasible():
    regs, cs, cov = setup_sets()
    assert exhaustive_cover(regs, cs, cov).selected == ("X", "Y")
    regs, cs, cov = setup_sets(True)
    result = exhaustive_cover(regs, cs, cov)
    assert result.selected == () and set(result.uncovered) == {"c"}


def test_exact_limit_is_typed_and_exact_is_reported():
    regs, cs, cov = setup_sets()
    with pytest.raises(CadFailure):
        exhaustive_cover(regs, cs, cov, max_candidates=13)
    assert exhaustive_cover(regs, cs, cov).optimality == "exact"
