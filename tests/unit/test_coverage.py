from fire_planner.placement import CandidatePosition, ProtectedRegion, DistanceMatrix, DistanceEntry
from fire_planner.placement import DeviceProfile, coverage_matrix, greedy_cover


def data():
    regions = tuple(ProtectedRegion(x, "r", ((0, 0),), True, cls)
                    for x, cls in (("a", "A"), ("b", "A"), ("c", "A")))
    candidates = tuple(CandidatePosition(x, (0, 0), "r", True)
                       for x in ("X", "Y", "Z"))
    sets = {"X": {"a", "b"}, "Y": {"b", "c"}, "Z": {"b"}}
    entries = tuple(DistanceEntry(c, r, 1 if r in sets[c] else 99)
                    for c in sets for r in ("a", "b", "c"))
    return regions, candidates, DistanceMatrix(entries, ())


def profile(classes=frozenset({"A"})):
    return DeviceProfile("p", "e", 2, 1.5, classes, "1A")


def test_greedy_reference_and_order_independence():
    regions, candidates, matrix = data()
    cov = coverage_matrix(matrix, regions, profile())
    assert greedy_cover(regions, candidates, cov).selected == ("X", "Y")
    assert greedy_cover(tuple(reversed(regions)), tuple(reversed(candidates)), cov).selected == ("X", "Y")


def test_class_mismatch_and_unknown_are_not_covered():
    regions, candidates, matrix = data()
    regions = (ProtectedRegion("a", "r", ((0, 0),), True, "B"),
                ProtectedRegion("u", "r", ((0, 0),), True, None))
    matrix = DistanceMatrix(tuple(DistanceEntry(c.candidate_id, r.region_id, 1)
                                  for c in candidates for r in regions), ())
    cov = coverage_matrix(matrix, regions, profile())
    assert not any(v[2] for v in cov.values)
