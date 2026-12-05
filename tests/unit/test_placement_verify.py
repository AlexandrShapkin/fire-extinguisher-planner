from dataclasses import replace
import pytest
from fire_planner.placement import *
from fire_planner.cad.diagnostics import CadFailure
from fire_planner.model.building import RoomAttributes
from shapely import box
from test_routing_graph import metric_model


def _constraints(**kwargs):
    return PlacementConstraints(max_mount_height_m=100, **kwargs)


def _profile(**kwargs):
    return DeviceProfile("p", "extinguisher", 30, 1.5, frozenset({"A"}), "1A",
                         kwargs.get("provenance", "certified"))


def _model(*, obstacle=()):
    model = metric_model((box(0, 0, 10, 10),), obstacles=obstacle)
    room = replace(model.rooms[0], attributes=RoomAttributes(("A",)))
    return replace(model, rooms=(room,))


def test_verifier_rejects_tampered_solution():
    model = _model()
    candidate = CandidatePosition("c", (1, 1), "0", True)
    region = ProtectedRegion("r", "0", ((9, 9),), True, "A")
    tampered = PlacementSolution(("c",), (), 0, "greedy")
    report = verify_placement(tampered, model=model, profile=replace(_profile(), max_distance_m=1),
                              candidates=(candidate,), protected=(region,), constraints=_constraints())
    assert not report.valid
    assert any(issue.code == "UNCOVERED_REGION" for issue in report.issues)
    honest = replace(tampered, uncovered=("r",))
    assert verify_placement(honest, model=model, profile=replace(_profile(), max_distance_m=1),
                            candidates=(candidate,), protected=(region,),
                            constraints=_constraints()).issues == report.issues


def test_verifier_rejects_duplicate_selection():
    model = _model()
    candidate = CandidatePosition("X", (1, 1), "0", True)
    region = ProtectedRegion("r", "0", ((1, 1),), True, "A")
    report = verify_placement(PlacementSolution(("X", "X"), (), 1, "greedy"),
                              model=model, profile=_profile(), candidates=(candidate,),
                              protected=(region,), constraints=_constraints())
    assert not report.valid
    assert any(issue.code == "DUPLICATE_SELECTION" for issue in report.issues)


def test_verifier_rejects_invalid_position():
    model = _model(obstacle=(box(4, 4, 6, 6),))
    candidate = CandidatePosition("blocked", (5, 5), "0", True)
    region = ProtectedRegion("r", "0", ((1, 1),), True, "A")
    report = verify_placement(PlacementSolution(("blocked",), (), 1, "greedy"),
                              model=model, profile=_profile(), candidates=(candidate,),
                              protected=(region,), constraints=_constraints())
    assert not report.valid
    assert any(issue.code == "INADMISSIBLE_POSITION" for issue in report.issues)


def test_per_floor_minimum_is_enforced():
    model = metric_model((box(0, 0, 4, 4), box(4, 0, 8, 4)))
    model = replace(model, rooms=tuple(replace(r, attributes=RoomAttributes(("A",)))
                                        for r in model.rooms))
    candidates = tuple(
        CandidatePosition(f"{room}:c{index}", (1 + 4 * int(room) + index, 1), room, True)
        for room in ("0", "1") for index in (0, 1)
    )
    regions = tuple(ProtectedRegion(f"{room}:r", room, ((1 + 4 * int(room), 1),), True, "A")
                    for room in ("0", "1"))
    report = verify_placement(PlacementSolution(("0:c0", "1:c0"), (), 2, "greedy"),
                              model=model, profile=_profile(), candidates=candidates,
                              protected=regions, constraints=_constraints(min_per_floor=2))
    assert report.valid
    fewer = verify_placement(PlacementSolution(("0:c0",), (), 1, "greedy"),
                              model=model, profile=_profile(), candidates=candidates,
                              protected=regions, constraints=_constraints(min_per_floor=2))
    assert not fewer.valid
    assert any(issue.code == "PER_FLOOR_MINIMUM" for issue in fewer.issues)
    greedy = greedy_cover(regions, candidates, Coverage(()), min_per_floor=2)
    assert len(greedy.selected) == 2


def test_sampling_limits_are_enforced():
    model = _model()
    with pytest.raises(CadFailure) as spacing:
        sample_candidates(model, spacing_m=0)
    assert spacing.value.code == "SAMPLING_ARGUMENTS_INVALID"
    with pytest.raises(CadFailure) as limited:
        sample_candidates(model, spacing_m=1, limits=SampleLimits(max_candidates=0))
    assert limited.value.code == "SAMPLING_LIMIT"


@pytest.mark.parametrize("value", [True, -1, 1.5, "1"])
def test_floor_minimum_types_fail_closed(value):
    with pytest.raises(CadFailure) as failure:
        PlacementConstraints(min_per_floor=value)
    assert failure.value.code == "CONSTRAINT_INVALID"


def test_zero_floor_minimum_is_a_noop():
    assert PlacementConstraints(min_per_floor=0, max_mount_height_m=1.5).min_per_floor == 0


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


def test_inadmissible_candidates_do_not_count_toward_floor_minimum():
    model = metric_model((box(0, 0, 4, 4),))
    model = replace(model, rooms=tuple(replace(r, attributes=RoomAttributes(("A",))) for r in model.rooms))
    candidates = (CandidatePosition("inside", (1, 1), "0", True),
                  CandidatePosition("outside", (10, 10), "0", True))
    region = ProtectedRegion("r", "0", ((1, 1),), True, "A")
    report = verify_placement(PlacementSolution(("inside", "outside"), (), 2, "exact"),
                              model=model, profile=_profile(), candidates=candidates,
                              protected=(region,), constraints=_constraints(min_per_floor=2))
    assert not report.valid
    assert any(issue.code == "INADMISSIBLE_POSITION" for issue in report.issues)
    assert any(issue.code == "PER_FLOOR_MINIMUM" for issue in report.issues)
