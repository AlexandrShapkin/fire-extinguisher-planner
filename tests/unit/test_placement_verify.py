from dataclasses import replace
from fire_planner.placement import *


def test_height_and_uncovered_checks_are_independent():
    r = ProtectedRegion("r", "r", ((0, 0),), True, "A")
    c = CandidatePosition("c", (0, 0), "r", True, mount_height_m=1.51)
    cov = Coverage((("c", "r", True),))
    report = verify_placement(greedy_cover((r,), (c,), cov),
                              (r,), cov, (c,), constraints={"max_mount_height_m": 1.5})
    assert not report.valid and {i.code for i in report.issues} == {"MOUNT_HEIGHT_EXCEEDED"}
    report = verify_placement(PlacementSolution(("c",), ("missing",), 1, "greedy"),
                              (r, ProtectedRegion("x", "r", ((0, 0),), True, "A")),
                              cov, (c,))
    assert any(i.code == "UNCOVERED_REGION" for i in report.issues)


def test_inadmissible_and_greedy_optimality_are_reported():
    r = ProtectedRegion("r", "r", ((0, 0),), True, "A")
    c = CandidatePosition("c", (0, 0), "r", False)
    cov = Coverage(())
    report = verify_placement(PlacementSolution(("c",), (), 1, "greedy"), (r,), cov, (c,))
    assert any(i.code == "INADMISSIBLE_POSITION" for i in report.issues)
    assert report.optimality == "greedy"
