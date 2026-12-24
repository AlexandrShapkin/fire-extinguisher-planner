"""Independent analytical sampled-coverage fixtures.

All distances and containment expectations are derived from the synthetic
geometry below (boxes, door coordinates and polygons), not from optimizer or
runtime report conclusions.
"""
from dataclasses import replace
from math import dist

import pytest
from shapely import Polygon, box

from fire_planner.cad.diagnostics import CadFailure
from fire_planner.model.building import RoomAttributes
from fire_planner.placement import (
    CandidatePosition, Coverage, DeviceProfile, EvidenceLimits, PlacementConstraints,
    PlacementSolution, ProtectedRegion, SampleLimits, build_distance_matrix,
    coverage_matrix, exhaustive_cover, greedy_cover, protected_regions, verify_placement,
)
from test_routing_graph import door, metric_model


def _model(polys, doors=(), obstacles=()):
    model = metric_model(tuple(polys), tuple(doors), tuple(obstacles))
    rooms = tuple(replace(room, attributes=RoomAttributes(("A",)))
                  for room in model.rooms)
    return replace(model, rooms=rooms)


def _profile(limit=30.0):
    return DeviceProfile("p", "extinguisher", limit, 1.5, frozenset({"A"}), "1A")


def _constraints(**kwargs):
    return PlacementConstraints(max_mount_height_m=100, **kwargs)


def test_near_sample_in_and_far_sample_out_are_independent():
    model = _model((box(0, 0, 10, 10),))
    candidate = CandidatePosition("c", (1, 1), "0", True)
    region = ProtectedRegion("room:0:R", "0", ((2, 1), (9, 9)), True, "A")
    matrix = build_distance_matrix(model, (candidate,), (region,))
    assert {entry.sample_id for entry in matrix.entries} == {
        "room:0:R:S0000", "room:0:R:S0001"}
    coverage = coverage_matrix(matrix, (region,), _profile(3.0))
    assert coverage.covers("c", "room:0:R:S0000") is True
    assert coverage.covers("c", "room:0:R:S0001") is False
    assert coverage.covers("c", "room:0:R") is False
    # Optimizer cannot use one near sample to discharge the far sample.
    solution = PlacementSolution(("c",), (), 1, "greedy")
    report = verify_placement(
        solution, model=model, profile=_profile(3.0), candidates=(candidate,),
        protected=(region,), constraints=_constraints())
    assert not report.valid
    assert any(issue.code == "UNCOVERED_REGION"
               and issue.ref == "room:0:R:S0001" for issue in report.issues)


def test_reachable_and_unreachable_samples_do_not_collapse():
    shell, hole = box(0, 0, 10, 10), box(4, 4, 6, 6)
    room = Polygon(shell.exterior, [hole.exterior])
    model = _model((room,))
    candidate = CandidatePosition("c", (1, 1), "0", True)
    region = ProtectedRegion("r", "0", ((2, 1), (5, 5)), True, "A")
    matrix = build_distance_matrix(model, (candidate,), (region,))
    lengths = {entry.sample_id: entry.length_m for entry in matrix.entries}
    assert lengths["r:S0000"] == pytest.approx(dist((1, 1), (2, 1)), abs=1e-9)
    assert lengths["r:S0001"] is None
    assert ("c", "r:S0001") in matrix.unreachable_samples
    coverage = coverage_matrix(matrix, (region,), _profile(30.0))
    assert coverage.covers("c", "r:S0000") is True
    assert coverage.covers("c", "r:S0001") is False
    report = verify_placement(
        PlacementSolution(("c",), (), 1, "greedy"), model=model,
        profile=_profile(30.0), candidates=(candidate,), protected=(region,),
        constraints=_constraints())
    assert not report.valid
    assert any(issue.code == "UNCOVERED_REGION" and issue.ref == "r:S0001"
               for issue in report.issues)


def test_two_devices_collectively_cover_samples_neither_covers_alone():
    model = _model((box(0, 0, 10, 4),))
    candidates = (
        CandidatePosition("X", (2, 2), "0", True),
        CandidatePosition("Y", (8, 2), "0", True),
    )
    region = ProtectedRegion("r", "0", ((3, 2), (7, 2)), True, "A")
    profile = _profile(4.0)
    matrix = build_distance_matrix(model, candidates, (region,))
    coverage = coverage_matrix(matrix, (region,), profile)
    assert coverage.covers("X", "r:S0000") is True
    assert coverage.covers("X", "r:S0001") is False
    assert coverage.covers("Y", "r:S0000") is False
    assert coverage.covers("Y", "r:S0001") is True
    assert greedy_cover((region,), candidates, coverage).selected == ("X", "Y")
    assert exhaustive_cover((region,), candidates, coverage).selected == ("X", "Y")
    partial = PlacementSolution(("X",), (), 1, "exact")
    report = verify_placement(
        partial, model=model, profile=profile, candidates=candidates,
        protected=(region,), constraints=_constraints())
    assert not report.valid
    assert any(issue.code == "UNCOVERED_REGION" and issue.ref == "r:S0001"
               for issue in report.issues)
    complete = PlacementSolution(("X", "Y"), (), 2, "exact")
    assert verify_placement(
        complete, model=model, profile=profile, candidates=candidates,
        protected=(region,), constraints=_constraints()).valid


def test_cross_room_route_uses_confirmed_opening_not_straight_line():
    open_model = _model(
        (box(0, 0, 4, 4), box(4, 0, 8, 4)),
        doors=(door(a=(4, 1.5), b=(4, 2.5), traversable=True),),
    )
    sealed_model = _model(
        (box(0, 0, 4, 4), box(4, 0, 8, 4)),
        doors=(door(a=(4, 1.5), b=(4, 2.5), traversable=False),),
    )
    candidate = CandidatePosition("c", (1, 1), "0", True)
    region = ProtectedRegion("other", "1", ((7, 3),), True, "A")
    euclidean = dist((1, 1), (7, 3))
    open_matrix = build_distance_matrix(open_model, (candidate,), (region,))
    open_length = open_matrix.entries[0].length_m
    assert open_length is not None
    # Route through the door centres is longer than a straight wall crossing.
    assert open_length > euclidean
    assert coverage_matrix(open_matrix, (region,), _profile(euclidean + 0.1)).covers(
        "c", "other:S0000") is False
    assert coverage_matrix(open_matrix, (region,), _profile(open_length + 1e-9)).covers(
        "c", "other:S0000") is True
    sealed_matrix = build_distance_matrix(sealed_model, (candidate,), (region,))
    assert sealed_matrix.entries[0].length_m is None
    assert coverage_matrix(sealed_matrix, (region,), _profile(30.0)).covers(
        "c", "other:S0000") is False


def test_wall_and_polygonal_obstacle_block_direct_route():
    walled = _model((box(0, 0, 4, 4), box(4, 0, 8, 4)), doors=())
    wall_candidate = CandidatePosition("c", (1, 2), "0", True)
    wall_region = ProtectedRegion("right", "1", ((7, 2),), True, "A")
    wall_matrix = build_distance_matrix(walled, (wall_candidate,), (wall_region,))
    assert wall_matrix.entries[0].length_m is None
    assert not coverage_matrix(wall_matrix, (wall_region,), _profile(5.0)).covers(
        "c", "right:S0000")

    # Convex polygonal (diamond) obstacle; direct segment crosses its interior.
    obstacle = Polygon(((4, 2), (6, 5), (4, 8), (2, 5)))
    model = _model((box(0, 0, 10, 10),), obstacles=(obstacle,))
    candidate = CandidatePosition("c", (1, 5), "0", True)
    region = ProtectedRegion("r", "0", ((9, 5),), True, "A")
    direct = dist((1, 5), (9, 5))
    matrix = build_distance_matrix(model, (candidate,), (region,))
    length = matrix.entries[0].length_m
    assert length is not None and length > direct
    assert coverage_matrix(matrix, (region,), _profile(direct)).covers(
        "c", "r:S0000") is False
    assert coverage_matrix(matrix, (region,), _profile(length + 1e-9)).covers(
        "c", "r:S0000") is True


def test_exact_distance_limit_is_inclusive_and_strictly_enforced():
    model = _model((box(0, 0, 10, 10),))
    candidate = CandidatePosition("c", (1, 1), "0", True)
    region = ProtectedRegion("r", "0", ((4, 5),), True, "A")
    assert dist((1, 1), (4, 5)) == 5.0
    matrix = build_distance_matrix(model, (candidate,), (region,))
    assert matrix.entries[0].length_m == pytest.approx(5.0, abs=1e-9)
    assert coverage_matrix(matrix, (region,), _profile(5.0)).covers("c", "r:S0000") is True
    assert coverage_matrix(
        matrix, (region,), _profile(5.0 - 1e-9)).covers("c", "r:S0000") is False
    assert verify_placement(
        PlacementSolution(("c",), (), 1, "exact"), model=model,
        profile=_profile(5.0), candidates=(candidate,), protected=(region,),
        constraints=_constraints()).valid
    assert not verify_placement(
        PlacementSolution(("c",), (), 1, "exact"), model=model,
        profile=_profile(5.0 - 1e-9), candidates=(candidate,), protected=(region,),
        constraints=_constraints()).valid


def test_verifier_rejects_inadmissible_candidate_flag_even_inside_geometry():
    model = _model((box(0, 0, 10, 10),))
    candidate = CandidatePosition("bad", (1, 1), "0", False,
                                  constraints=("ROOM_NO_ADMISSIBLE_AREA",))
    region = ProtectedRegion("r", "0", ((1, 1),), True, "A")
    report = verify_placement(
        PlacementSolution(("bad",), (), 1, "greedy"), model=model,
        profile=_profile(30.0), candidates=(candidate,), protected=(region,),
        constraints=_constraints())
    assert not report.valid
    assert any(issue.code == "INADMISSIBLE_POSITION" for issue in report.issues)


def test_occupied_samples_are_classified_and_not_required():
    obstacle = box(3, 3, 7, 7)
    model = _model((box(0, 0, 10, 10),), obstacles=(obstacle,))
    regions = protected_regions(model, spacing_m=2)
    assert regions == protected_regions(model, spacing_m=2)
    base = regions[0]
    assert base.sampling_state == "partial_occupied"
    assert len(base.points) == 16
    assert len(base.required_points) == 12
    assert len(base.occupied_points) == 4
    assert set(base.occupied_points) == {(4, 4), (4, 6), (6, 4), (6, 6)}
    assert len(base.sample_ids) == len(set(base.sample_ids)) == 16
    assert len(base.required_sample_ids) == 12
    assert all(not obstacle.covers(__import__("shapely").geometry.Point(p))
               for p in base.required_points)
    # Required samples remain individually coverable; occupied blocked samples
    # are excluded explicitly instead of becoming unreachable obligations.
    candidate = CandidatePosition("c", (2, 2), "0", True)
    region = ProtectedRegion(
        "r", "0", base.points, True, "A",
        sample_ids=base.sample_ids, sample_statuses=base.sample_statuses)
    report = verify_placement(
        PlacementSolution(("c",), (), 1, "exact"), model=model,
        profile=_profile(30.0), candidates=(candidate,), protected=(region,),
        constraints=_constraints())
    assert report.valid, report.issues


def test_empty_and_fully_occupied_regions_fail_closed_distinctly():
    tiny = _model((box(0, 0, 2, 2),))
    generated = protected_regions(tiny, spacing_m=2)
    assert len(generated) == 1 and generated[0].required_samples
    # Explicit missing evidence remains distinct from occupied sampled points.
    empty_regions = (ProtectedRegion("room:0:R", "0", (), False, "A"),)
    assert empty_regions[0].points == ()
    assert empty_regions[0].sampled is False
    assert empty_regions[0].sampling_state == "missing"
    empty_report = verify_placement(
        PlacementSolution((), (), 0, "exact"), model=tiny, profile=_profile(),
        candidates=(), protected=empty_regions, constraints=_constraints())
    assert not empty_report.valid
    assert any(issue.code == "REGION_SAMPLING_MISSING" for issue in empty_report.issues)

    blocked = _model((box(0, 0, 4, 4),), obstacles=(box(0, 0, 4, 4),))
    occupied = protected_regions(blocked, spacing_m=1)
    assert len(occupied) == 1
    assert occupied[0].sampled is True
    assert occupied[0].required_points == ()
    assert occupied[0].occupied_points
    assert occupied[0].sampling_state == "all_occupied"
    occupied_report = verify_placement(
        PlacementSolution((), (), 0, "exact"), model=blocked, profile=_profile(),
        candidates=(), protected=occupied, constraints=_constraints())
    assert not occupied_report.valid
    assert any(issue.code == "NO_WALKABLE_SAMPLES" for issue in occupied_report.issues)
    assert not any(issue.code == "REGION_SAMPLING_MISSING"
                   for issue in occupied_report.issues)
    coverage = coverage_matrix(
        build_distance_matrix(blocked, (), occupied), occupied, _profile())
    assert not coverage.covers("any", occupied[0].region_id)


def test_resource_budgets_include_samples_and_sample_candidate_expansion():
    model = _model((box(0, 0, 10, 10),))
    with pytest.raises(CadFailure) as sample_limit:
        protected_regions(model, spacing_m=2, limits=SampleLimits(max_samples=4))
    assert sample_limit.value.code == "SAMPLING_LIMIT"
    regions = protected_regions(model, spacing_m=2)
    assert len(regions[0].points) == 16
    candidates = tuple(CandidatePosition(f"c{i}", (1 + i, 1), "0", True)
                       for i in range(2))
    with pytest.raises(CadFailure) as expansion:
        build_distance_matrix(model, candidates, regions,
                              limits=SampleLimits(max_expansion=16))
    assert expansion.value.code == "SAMPLING_LIMIT"
    with pytest.raises(CadFailure) as verify_expansion:
        verify_placement(
            PlacementSolution((), (), 0, "greedy"), model=model,
            profile=_profile(), candidates=candidates, protected=regions,
            constraints=_constraints(max_expansion=16))
    assert verify_expansion.value.code == "CONSTRAINT_INVALID"


def test_verifier_evidence_reconstructs_collective_coverage_and_critical_route():
    model = _model((box(0, 0, 10, 4),))
    candidates = (
        CandidatePosition("X", (2, 2), "0", True),
        CandidatePosition("Y", (8, 2), "0", True),
    )
    region = ProtectedRegion("r", "0", ((3, 2), (7, 2)), True, "A")
    profile = _profile(4.0)
    report = verify_placement(
        PlacementSolution(("X", "Y"), (), 2, "exact"), model=model,
        profile=profile, candidates=candidates, protected=(region,),
        constraints=_constraints(max_distance_m=4.0))
    assert report.valid
    evidence = report.evidence
    assert evidence["schema_version"] == "coverage-evidence-v1"
    assert evidence["verification_valid"] is True
    assert evidence["counts"] == {
        "regions": 1, "required_samples": 2, "covered_samples": 2,
        "uncovered_samples": 0, "occupied_samples": 0,
        "missing_regions": 0, "all_occupied_regions": 0,
    }
    assert evidence["limits"]["effective_distance_limit_m"] == 4.0
    assert {item["candidate_id"] for item in evidence["selected_devices"]} == {"X", "Y"}
    assert all(item["verified_eligible"] for item in evidence["selected_devices"])
    samples = evidence["regions"][0]["samples"]
    assert [sample["sample_id"] for sample in samples] == ["r:S0000", "r:S0001"]
    assert [(sample["x"], sample["y"]) for sample in samples] == [(3.0, 2.0), (7.0, 2.0)]
    assert [sample["witness"]["candidate_id"] for sample in samples] == ["X", "Y"]
    for sample in samples:
        witness = sample["witness"]
        assert sample["status"] == "covered"
        assert witness["length_m"] == pytest.approx(1.0, abs=1e-9)
        assert len(witness["checked_segments"]) == 1
        a, b, length = witness["checked_segments"][0]
        expected_start = (2.0, 2.0) if witness["candidate_id"] == "X" else (8.0, 2.0)
        assert tuple(a) == expected_start
        assert tuple(b) == (sample["x"], sample["y"])
        assert length == pytest.approx(witness["length_m"], abs=1e-9)
    assert evidence["maximum_checked_qualifying_distance_m"] == pytest.approx(1.0)
    critical = evidence["critical_route"]
    assert critical["length_m"] == pytest.approx(1.0)
    assert critical["sample_id"] == "r:S0000"
    assert evidence["maximum_checked_qualifying_distance_m"] == pytest.approx(1.0)


def test_verifier_evidence_real_cross_room_portal_and_sealed_wall():
    open_model = _model(
        (box(0, 0, 4, 4), box(4, 0, 8, 4)),
        doors=(door(a=(4, 1.5), b=(4, 2.5), traversable=True),),
    )
    sealed_model = _model(
        (box(0, 0, 4, 4), box(4, 0, 8, 4)),
        doors=(door(a=(4, 1.5), b=(4, 2.5), traversable=False),),
    )
    candidate = CandidatePosition("c", (1, 1), "0", True)
    region = ProtectedRegion("other", "1", ((7, 3),), True, "A")
    expected = (2 ** 0.5) * 2 + 4
    open_report = verify_placement(
        PlacementSolution(("c",), (), 1, "greedy"), model=open_model,
        profile=_profile(30.0), candidates=(candidate,), protected=(region,),
        constraints=_constraints())
    assert open_report.valid
    evidence = open_report.evidence
    sample = evidence["regions"][0]["samples"][0]
    assert sample["room_id"] == "1"
    witness = sample["witness"]
    assert witness["selected_room_id"] == "0"
    assert witness["length_m"] == pytest.approx(expected, abs=1e-9)
    points = [(tuple(seg[0]), tuple(seg[1])) for seg in witness["checked_segments"]]
    assert points[0][0] == (1.0, 1.0)
    assert points[-1][1] == (7.0, 3.0)
    assert any(abs(a[0] - 4.0) < 1e-9 and abs(a[1] - 2.0) < 1e-9
               or abs(b[0] - 4.0) < 1e-9 and abs(b[1] - 2.0) < 1e-9
               for a, b in points)
    assert all(abs(segment[2] - dist(tuple(segment[0]), tuple(segment[1]))) < 1e-9
               for segment in witness["checked_segments"])
    assert evidence["critical_route"]["length_m"] == pytest.approx(expected, abs=1e-9)
    assert evidence["maximum_checked_qualifying_distance_m"] == pytest.approx(expected, abs=1e-9)

    sealed_report = verify_placement(
        PlacementSolution(("c",), (), 1, "greedy"), model=sealed_model,
        profile=_profile(30.0), candidates=(candidate,), protected=(region,),
        constraints=_constraints())
    assert not sealed_report.valid
    sealed_evidence = sealed_report.evidence
    assert sealed_evidence["verification_valid"] is False
    sealed_sample = sealed_evidence["regions"][0]["samples"][0]
    assert sealed_sample["status"] == "uncovered"
    assert sealed_sample["witness"] is None
    assert sealed_sample["uncovered_reason"] == "UNREACHABLE"
    assert sealed_evidence["critical_route"] is None
    assert sealed_evidence["maximum_checked_qualifying_distance_m"] is None


def test_verifier_evidence_failure_reasons_and_fake_coverage_is_rejected():
    model = _model((box(0, 0, 10, 10),))
    candidate = CandidatePosition("c", (1, 1), "0", True)
    region = ProtectedRegion("r", "0", ((2, 1), (9, 9)), True, "A")
    fake = Coverage((("c", "r:S0000", True), ("c", "r:S0001", True)))
    assert fake.covers("c", "r:S0000") is True and fake.covers("c", "r:S0001") is True
    report = verify_placement(
        PlacementSolution(("c",), (), 1, "exact"), model=model, profile=_profile(3.0),
        candidates=(candidate,), protected=(region,), constraints=_constraints())
    assert not report.valid
    evidence = report.evidence
    assert evidence["verification_valid"] is False
    covered, uncovered = evidence["regions"][0]["samples"]
    assert covered["status"] == "covered" and covered["witness"]["candidate_id"] == "c"
    assert uncovered["status"] == "uncovered" and uncovered["witness"] is None
    assert uncovered["uncovered_reason"] == "OVER_LIMIT"
    assert uncovered["closest_checked_length_m"] > 3.0
    assert evidence["counts"]["covered_samples"] == 1
    assert evidence["counts"]["uncovered_samples"] == 1

    bad_candidate = CandidatePosition("bad", (1, 1), "0", False)
    point_region = ProtectedRegion("r", "0", ((1, 1),), True, "A")
    inadmissible = verify_placement(
        PlacementSolution(("bad",), (), 1, "greedy"), model=model,
        profile=_profile(30.0), candidates=(bad_candidate,), protected=(point_region,),
        constraints=_constraints())
    assert not inadmissible.valid
    assert inadmissible.evidence["regions"][0]["samples"][0]["uncovered_reason"] == "INADMISSIBILITY"
    assert inadmissible.evidence["regions"][0]["samples"][0]["witness"] is None
    assert inadmissible.evidence["selected_devices"][0]["verified_eligible"] is False

    shell, hole = box(0, 0, 10, 10), box(4, 4, 6, 6)
    holed = _model((Polygon(shell.exterior, [hole.exterior]),))
    unreachable_region = ProtectedRegion("r", "0", ((5, 5),), True, "A")
    unreachable = verify_placement(
        PlacementSolution(("c",), (), 1, "greedy"), model=holed,
        profile=_profile(30.0), candidates=(candidate,), protected=(unreachable_region,),
        constraints=_constraints())
    assert not unreachable.valid
    assert unreachable.evidence["regions"][0]["samples"][0]["uncovered_reason"] == "UNREACHABLE"

    distance_region = ProtectedRegion("r", "0", ((4, 5),), True, "A")
    limited = verify_placement(
        PlacementSolution(("c",), (), 1, "exact"), model=model,
        profile=_profile(30.0), candidates=(candidate,), protected=(distance_region,),
        constraints=_constraints(max_distance_m=4.0))
    assert not limited.valid
    sample = limited.evidence["regions"][0]["samples"][0]
    assert sample["uncovered_reason"] == "OVER_LIMIT"
    assert sample["closest_checked_length_m"] == pytest.approx(5.0)
    assert limited.evidence["limits"]["effective_distance_limit_m"] == 4.0
    assert limited.evidence["limits"]["constraint_max_distance_m"] == 4.0


def test_verifier_evidence_limits_fail_closed_without_truncation():
    model = _model((box(0, 0, 10, 10),))
    candidate = CandidatePosition("c", (1, 1), "0", True)
    region = ProtectedRegion("r", "0", ((2, 1),), True, "A")
    with pytest.raises(CadFailure) as sample_limit:
        verify_placement(
            PlacementSolution(("c",), (), 1, "exact"), model=model, profile=_profile(30.0),
            candidates=(candidate,), protected=(region,), constraints=_constraints(),
            evidence_limits=EvidenceLimits(max_samples=0))
    assert sample_limit.value.code == "EVIDENCE_LIMIT"
    with pytest.raises(CadFailure) as segment_limit:
        verify_placement(
            PlacementSolution(("c",), (), 1, "exact"), model=model, profile=_profile(30.0),
            candidates=(candidate,), protected=(region,), constraints=_constraints(),
            evidence_limits=EvidenceLimits(max_segments=0))
    assert segment_limit.value.code == "EVIDENCE_LIMIT"
