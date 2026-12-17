import json
import hashlib
import subprocess
import sys
from types import SimpleNamespace
from pathlib import Path
import pytest


def _write_two_room_dxf(path):
    path.write_text(
        """0
SECTION
2
ENTITIES
0
LINE
8
0
10
0
20
0
11
5000
21
0
0
LINE
8
0
10
5000
20
0
11
5000
21
1550
0
LINE
8
0
10
5000
20
2450
11
5000
21
4000
0
LINE
8
0
10
5000
20
4000
11
0
21
4000
0
LINE
8
0
10
0
20
4000
11
0
21
0
0
LINE
8
0
10
5000
20
0
11
10000
21
0
0
LINE
8
0
10
10000
20
0
11
10000
21
4000
0
LINE
8
0
10
10000
20
4000
11
5000
21
4000
0
ENDSEC
0
EOF
""",
        encoding="utf-8",
    )


def test_place_cli_reports_cad_failure_as_json(tmp_path):
    result = subprocess.run(
        [sys.executable, "-m", "fire_planner", "place", str(tmp_path / "missing.dxf"),
         "--review", str(tmp_path / "review.json"), "--metres-per-unit", "1"],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 1
    assert json.loads(result.stderr)["code"] == "SOURCE_READ_FAILED"


def _two_room_inputs(tmp_path):
    source = tmp_path / "two-room.dxf"
    _write_two_room_dxf(source)
    fingerprint = hashlib.sha256(source.read_bytes()).hexdigest()
    review = tmp_path / "review.json"
    review.write_text(json.dumps({
        "schema": "geometry-review-v1",
        "source_sha256": fingerprint,
        "base_revision": 0,
        "decisions": [
            {
                "kind": kind,
                "candidate_id": f"{kind}:{fingerprint[:12]}:Model:{index}",
                "action": "confirm",
                "payload": None,
                "note": "",
                "reviewer": "test",
                "decided_at": "2026-12-02T00:00:00Z",
            }
            for kind, count in (("room", 2), ("wall", 6), ("door", 1))
            for index in range(count)
        ],
    }), encoding="utf-8")
    attributes = tmp_path / "attributes.json"
    attributes.write_text(json.dumps({
        f"room:{fingerprint[:12]}:Model:0": {"fire_classes": ["A"]},
        f"room:{fingerprint[:12]}:Model:1": {"fire_classes": ["A"]},
    }), encoding="utf-8")
    return source, review, attributes


def _run_two_room_placement(tmp_path, max_distance, profile=None, min_per_floor=None):
    source, review, attributes = _two_room_inputs(tmp_path)
    command = [
            sys.executable, "-m", "fire_planner", "place", str(source),
            "--metres-per-unit", "0.001", "--spacing-m", "2",
            "--max-distance-m", str(max_distance),
            "--review", str(review),
            "--attributes-json", str(attributes),
        ]
    if min_per_floor is not None:
        command.extend(["--min-per-floor", str(min_per_floor)])
    if profile is not None:
        profile_path = tmp_path / "profile.json"
        profile_path.write_text(json.dumps(profile), encoding="utf-8")
        command.extend(["--profile-json", str(profile_path)])
    return subprocess.run(command,
        capture_output=True, text=True, check=False,
    )


def test_feasible_placement_is_valid(tmp_path):
    result = _run_two_room_placement(tmp_path, 15)
    payload = json.loads(result.stdout)
    assert result.returncode == 0
    assert payload["status"] == "placement_valid"
    assert len(payload["placement"]["selected"]) == 1
    assert payload["placement"]["uncovered"] == []
    assert payload["verification"]["valid"] is True
    assert payload["verification"]["issues"] == []
    assert payload["report"]["normative_compliance"] is False
    assert payload["report"]["profile"]["mode"] == "experimental"


def test_tight_max_distance_is_infeasible_with_uncovered_regions(tmp_path):
    result = _run_two_room_placement(tmp_path, 0.05)
    payload = json.loads(result.stdout)
    assert result.returncode == 2
    assert payload["status"] == "placement_infeasible"
    assert payload["placement"]["selected"] == []
    assert payload["placement"]["uncovered"]
    assert payload["verification"]["valid"] is False
    assert any(issue["code"] == "UNCOVERED_REGION"
               for issue in payload["verification"]["issues"])


def test_profile_requires_explicit_classes_and_provenance(tmp_path):
    missing = _run_two_room_placement(tmp_path, 15, {"provenance": "certified"})
    assert missing.returncode == 1
    assert json.loads(missing.stderr)["code"] == "PROFILE_UNSPECIFIED"
    experimental = _run_two_room_placement(
        tmp_path, 15, {"fire_classes": ["A"], "provenance": "experimental"})
    payload = json.loads(experimental.stdout)
    assert experimental.returncode == 0
    assert payload["verification"]["compliance_authorized"] is False
    assert "EXPERIMENTAL_PROFILE" in payload["verification"]["diagnostics"]


def test_model_command_uses_shared_pipeline():
    source = Path("src/fire_planner/cli/model_command.py").read_text(encoding="utf-8")
    assert "build_building_model(" not in source
    assert "build_metric_model(" in source


def test_bridge_authorization_does_not_override_sampled_compliance():
    from types import SimpleNamespace
    from fire_planner.cli.place_command import normative_report_authorized
    verified = SimpleNamespace(provenance=SimpleNamespace(value="VERIFIED_RULE"))
    assert normative_report_authorized(sampled_coverage=True, bridge_authorized=True,
                                       constraints=(verified,), rejected_constraints=()) is False


def test_cli_min_per_floor_reaches_exact_path(tmp_path):
    result = _run_two_room_placement(tmp_path, 15, min_per_floor=1)
    payload = json.loads(result.stdout)
    assert result.returncode == 0
    assert payload["placement"]["optimality"] == "exact"
    assert len(payload["placement"]["selected"]) >= 1


def test_cli_zero_min_per_floor_is_a_noop(tmp_path):
    result = _run_two_room_placement(tmp_path, 15, min_per_floor=0)
    assert result.returncode == 0
    assert json.loads(result.stdout)["status"] == "placement_valid"


def test_run_place_authorized_bridge_still_blocks_normative_verifier(monkeypatch, capsys, tmp_path):
    from dataclasses import replace
    from types import SimpleNamespace
    from datetime import date
    import fire_planner.cli.place_command as command
    from fire_planner.placement.greedy import PlacementSolution
    from fire_planner.placement.verify import VerificationReport
    from fire_planner.rules.bundle import EffectiveInterval, Verification
    from fire_planner.rules.constraints import (
        ConstraintBridge, ConstraintKind, ConstraintProvenance, PlacementConstraint,
    )

    constraint = PlacementConstraint(
        "r:MIN_PER_FLOOR", ConstraintKind.MIN_PER_FLOOR, 1, "count", "building", "r",
        "bundle", "a" * 64, EffectiveInterval(date(2020, 1, 1), date(2030, 1, 1)),
        Verification.VERIFIED, ConstraintProvenance.VERIFIED_RULE)
    bridge = ConstraintBridge((constraint,), (), True)
    empty_model = SimpleNamespace(revision=1, rooms=())
    empty_solution = PlacementSolution((), (), 0, "exact")
    monkeypatch.setattr(command, "build_reviewed_model", lambda *a, **k: empty_model)
    monkeypatch.setattr(command, "sample_candidates", lambda *a, **k: ())
    monkeypatch.setattr(command, "protected_regions", lambda *a, **k: ())
    monkeypatch.setattr(command, "build_distance_matrix", lambda *a, **k: SimpleNamespace(entries=(), unreachable=()))
    seen = {}
    optimization_calls = []
    def coverage(*args, **kwargs):
        seen["coverage"] = kwargs["constraints"]
        return SimpleNamespace(covers=lambda *x: False)
    monkeypatch.setattr(command, "coverage_matrix", coverage)
    monkeypatch.setattr(command, "greedy_cover",
                        lambda *a, **k: (optimization_calls.append("greedy") or
                                         seen.__setitem__("greedy", k["constraints"]) or empty_solution))
    monkeypatch.setattr(command, "exhaustive_cover",
                        lambda *a, **k: (optimization_calls.append("exact") or
                                         seen.__setitem__("exact", k["constraints"]) or empty_solution))
    captured = {}
    verify_calls = []
    def verify(*args, **kwargs):
        verify_calls.append(kwargs["constraints"])
        captured["authorized"] = kwargs["constraints"].normative_authorized
        seen["verify"] = kwargs["constraints"]
        return VerificationReport(True, (), (), "exact", False, ())
    monkeypatch.setattr(command, "verify_placement", verify)
    monkeypatch.setattr(command, "probe", lambda *a: SimpleNamespace(
        fingerprint=SimpleNamespace(sha256="a" * 64, size_bytes=1),
        format=SimpleNamespace(value="DXF")))
    monkeypatch.setattr("fire_planner.routing.graph.build_graph", lambda *a: SimpleNamespace())
    monkeypatch.setattr("fire_planner.routing.graph.domain_from_model", lambda *a: SimpleNamespace())
    assert command.run_place(tmp_path / "source.dxf", constraints=bridge) == 0
    payload = json.loads(capsys.readouterr().out)
    assert captured["authorized"] is False
    assert len({id(value) for value in seen.values()}) == 1
    assert payload["report"]["normative_compliance"] is False
    assert payload["report"]["rules"]["bridge_authorized"] is False
    unsupported = replace(
        constraint, constraint_id="r:MIN_RANK", kind=ConstraintKind.MIN_RANK,
        value="2A", unit="rank",
    )
    unsupported_bridge = ConstraintBridge((unsupported,), (), True)
    assert command.run_place(tmp_path / "source.dxf", constraints=unsupported_bridge) == 1
    assert json.loads(capsys.readouterr().err)["code"] == "CONSTRAINT_INVALID"
    duplicate_bridge = replace(bridge, constraints=(constraint, replace(constraint, constraint_id="r2:MIN_PER_FLOOR")))
    assert command.run_place(tmp_path / "source.dxf", constraints=duplicate_bridge) == 0
    duplicate_payload = json.loads(capsys.readouterr().out)
    assert len(duplicate_payload["constraints"]["applied"]) == 1
    assert duplicate_payload["constraints"]["deduplicated"] == ["r:MIN_PER_FLOOR"]
    experimental = replace(
        constraint, constraint_id="r2:MIN_PER_FLOOR",
        provenance=ConstraintProvenance.EXPERIMENTAL)
    first = replace(bridge, constraints=(experimental, constraint))
    second = replace(bridge, constraints=(constraint, experimental))
    assert command.run_place(tmp_path / "source.dxf", constraints=first) == 0
    first_payload = json.loads(capsys.readouterr().out)
    assert command.run_place(tmp_path / "source.dxf", constraints=second) == 0
    second_payload = json.loads(capsys.readouterr().out)
    first_payload["report"].pop("runtime_s", None)
    second_payload["report"].pop("runtime_s", None)
    assert first_payload == second_payload
    assert first_payload["constraints"]["applied"][0]["provenance"] == "VERIFIED_RULE"
    assert first_payload["constraints"]["deduplicated"] == ["r2:MIN_PER_FLOOR"]
    assert [row["id"] for row in first_payload["constraints"]["contributors"]] == ["r:MIN_PER_FLOOR", "r2:MIN_PER_FLOOR"]
    assert first_payload["constraints"]["rejected"] == []
    verify_calls_before_conflict = len(verify_calls)
    optimization_calls_before_conflict = len(optimization_calls)
    conflict_bridge = replace(bridge, constraints=(constraint, replace(constraint, constraint_id="r2:MIN_PER_FLOOR", value=2)))
    assert command.run_place(tmp_path / "source.dxf", constraints=conflict_bridge) == 1
    conflict_payload = json.loads(capsys.readouterr().err)
    assert conflict_payload["code"] == "CONSTRAINT_CONFLICT"
    assert [row["id"] for row in conflict_payload["rejected"]] == [
        "r:MIN_PER_FLOOR", "r2:MIN_PER_FLOOR"]
    assert "applied" not in conflict_payload
    assert "deduplicated" not in conflict_payload
    assert len(verify_calls) == verify_calls_before_conflict
    assert len(optimization_calls) == optimization_calls_before_conflict
    explicit_conflict_bridge = replace(
        bridge, constraints=(replace(constraint, value=2),))
    assert command.run_place(
        tmp_path / "source.dxf", constraints=explicit_conflict_bridge,
        min_per_floor=1) == 1
    explicit_payload = json.loads(capsys.readouterr().err)
    assert explicit_payload["code"] == "CONSTRAINT_CONFLICT"
    assert explicit_payload["provenance"] == "EXPLICIT_CLI"
    assert explicit_payload["value"] == 1
    assert [row["id"] for row in explicit_payload["rejected"]] == [
        "r:MIN_PER_FLOOR", "cli:min_per_floor"]
    assert explicit_payload["rejected"][0]["source_rule_id"] == "r"
    assert explicit_payload["rejected"][0]["bundle_id"] == "bundle"
    assert explicit_payload["rejected"][0]["bundle_hash"] == "a" * 64
    assert explicit_payload["rejected"][1]["provenance"] == "EXPLICIT_CLI"
    assert explicit_payload["rejected"][1]["value"] == 1
    assert explicit_payload["rejected"][1]["source_rule_id"] is None
    assert explicit_payload["rejected"][1]["bundle_id"] is None
    assert explicit_payload["rejected"][1]["bundle_hash"] is None
    assert explicit_payload["rejected"][1]["verification"] is None
    assert explicit_payload["rejected"][1]["effective"] is None
    assert len(verify_calls) == verify_calls_before_conflict
    assert len(optimization_calls) == optimization_calls_before_conflict


@pytest.mark.parametrize("rule_values", [(1, 1), (1, 2), (2, 2)])
@pytest.mark.parametrize("reverse", [False, True])
def test_cli_minimum_grouping_is_order_invariant_and_fail_closed(
        monkeypatch, capsys, tmp_path, rule_values, reverse):
    from datetime import date
    import fire_planner.cli.place_command as command
    from fire_planner.placement.greedy import PlacementSolution
    from fire_planner.placement.verify import VerificationReport
    from fire_planner.rules.bundle import EffectiveInterval, Verification
    from fire_planner.rules.constraints import (
        ConstraintBridge, ConstraintKind, ConstraintProvenance, PlacementConstraint,
    )

    def rule_constraint(identifier, value):
        return PlacementConstraint(
            identifier, ConstraintKind.MIN_PER_FLOOR, value, "count", "building",
            identifier, "bundle", "a" * 64,
            EffectiveInterval(date(2020, 1, 1), date(2030, 1, 1)),
            Verification.VERIFIED, ConstraintProvenance.VERIFIED_RULE)

    rows = tuple(
        rule_constraint(identifier, value)
        for identifier, value in zip(("rule:a", "rule:b"), rule_values)
    )
    if reverse:
        rows = rows[::-1]
    bridge = ConstraintBridge(rows, (), True, as_of=date(2026, 12, 2))
    empty_model = SimpleNamespace(revision=1, rooms=())
    empty_solution = PlacementSolution((), (), 0, "exact")
    optimizer_calls = []
    monkeypatch.setattr(command, "build_reviewed_model", lambda *a, **k: empty_model)
    monkeypatch.setattr(command, "sample_candidates", lambda *a, **k: ())
    monkeypatch.setattr(command, "protected_regions", lambda *a, **k: ())
    monkeypatch.setattr(command, "build_distance_matrix",
                        lambda *a: SimpleNamespace(entries=(), unreachable=()))
    monkeypatch.setattr(command, "coverage_matrix",
                        lambda *a, **k: SimpleNamespace(covers=lambda *x: False))
    monkeypatch.setattr(command, "greedy_cover",
                        lambda *a, **k: (optimizer_calls.append("greedy") or empty_solution))
    monkeypatch.setattr(command, "exhaustive_cover",
                        lambda *a, **k: (optimizer_calls.append("exact") or empty_solution))
    monkeypatch.setattr(command, "verify_placement",
                        lambda *a, **k: VerificationReport(True, (), (), "exact", False, ()))
    monkeypatch.setattr(command, "probe", lambda *a: SimpleNamespace(
        fingerprint=SimpleNamespace(sha256="a" * 64, size_bytes=1),
        format=SimpleNamespace(value="DXF")))
    monkeypatch.setattr("fire_planner.routing.graph.build_graph", lambda *a: SimpleNamespace())
    monkeypatch.setattr("fire_planner.routing.graph.domain_from_model", lambda *a: SimpleNamespace())

    result = command.run_place(
        tmp_path / "source.dxf", constraints=bridge, min_per_floor=1)
    if rule_values == (1, 1):
        assert result == 0
        payload = json.loads(capsys.readouterr().out)
        payload["report"].pop("runtime_s", None)
        assert payload["constraints"]["rejected"] == []
        assert payload["constraints"]["applied"][0]["provenance"] == "VERIFIED_RULE"
        assert [row["id"] for row in payload["constraints"]["contributors"]] == [
            "rule:a", "rule:b", "cli:min_per_floor"]
        assert payload["constraints"]["deduplicated"] == ["rule:b", "cli:min_per_floor"]
        assert optimizer_calls == ["greedy", "exact"]
    else:
        assert result == 1
        payload = json.loads(capsys.readouterr().err)
        assert payload == {
            "code": "CONSTRAINT_CONFLICT",
            "message": "placement constraints conflict",
            "provenance": "EXPLICIT_CLI",
            "value": 1,
            "rejected": [
                {
                        "id": "rule:a", "kind": "MIN_PER_FLOOR", "value": rule_values[0],
                    "unit": "count", "scope": "building", "source_rule_id": "rule:a",
                    "bundle_id": "bundle", "bundle_hash": "a" * 64,
                    "verification": "VERIFIED", "provenance": "VERIFIED_RULE",
                    "effective": {"start": "2020-01-01", "end": "2030-01-01"},
                },
                {
                        "id": "rule:b", "kind": "MIN_PER_FLOOR", "value": rule_values[1],
                    "unit": "count", "scope": "building", "source_rule_id": "rule:b",
                    "bundle_id": "bundle", "bundle_hash": "a" * 64,
                    "verification": "VERIFIED", "provenance": "VERIFIED_RULE",
                    "effective": {"start": "2020-01-01", "end": "2030-01-01"},
                },
                {
                    "id": "cli:min_per_floor", "kind": "MIN_PER_FLOOR", "value": 1,
                    "unit": "count", "scope": "building", "source_rule_id": None,
                    "bundle_id": None, "bundle_hash": None, "verification": None,
                    "provenance": "EXPLICIT_CLI", "effective": None,
                },
            ],
        }
        assert optimizer_calls == []
    # Running the opposite permutation must produce byte-identical evidence.
    optimizer_calls.clear()
    opposite = ConstraintBridge(rows[::-1], (), True, as_of=date(2026, 12, 2))
    opposite_result = command.run_place(
        tmp_path / "source.dxf", constraints=opposite, min_per_floor=1)
    if rule_values == (1, 1):
        assert opposite_result == 0
        opposite_payload = json.loads(capsys.readouterr().out)
        opposite_payload["report"].pop("runtime_s", None)
    else:
        assert opposite_result == 1
        opposite_payload = json.loads(capsys.readouterr().err)
        assert opposite_payload["rejected"] == payload["rejected"]
        assert optimizer_calls == []
    assert json.dumps(opposite_payload, sort_keys=True, separators=(",", ":")) == \
        json.dumps(payload, sort_keys=True, separators=(",", ":"))


def test_evaluator_bridge_reaches_real_place_report_with_all_equivalent_refs(
        capsys, tmp_path):
    from datetime import date
    from fire_planner.rules.bundle import (
        AttrEquals, EffectiveInterval, Obligation, Rule, Verification, make_bundle,
    )
    from fire_planner.rules.engine import evaluate_room
    from fire_planner.rules.constraints import constraints_from_evaluation
    from fire_planner.cli.place_command import run_place

    initial = _run_two_room_placement(tmp_path, 15)
    assert initial.returncode == 0
    source = tmp_path / "two-room.dxf"
    review = tmp_path / "review.json"
    attributes = tmp_path / "attributes.json"
    rules = tuple(
        Rule(rule_id, "source", "edition", paragraph,
             EffectiveInterval(date(2020, 1, 1)),
             AttrEquals("purpose", "public"),
             Obligation("floor_minimum", 1, "count"))
        for rule_id, paragraph in (("RULE-A", "p400.1"), ("RULE-B", "p400.2"))
    )
    bundle = make_bundle("v1", "bundle", rules, Verification.VERIFIED, "reviewer")
    evaluation = evaluate_room(
        None, bundle,
        SimpleNamespace(purpose="public", floor_count=1, fire_classes=frozenset()),
        (), as_of=date(2026, 12, 2))
    bridge = constraints_from_evaluation(
        evaluation, bundle=bundle, as_of=date(2026, 12, 2))
    assert bridge.normative_authorized
    assert {row.source_rule_id for row in bridge.constraints} == {"RULE-A", "RULE-B"}
    assert run_place(source, review=review, metres_per_unit=0.001,
                     attributes_json=attributes, constraints=bridge) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["constraints"]["applied"][0]["source_rule_id"] in {"RULE-A", "RULE-B"}
    assert {row["source_rule_id"] for row in payload["constraints"]["contributors"]} == {
        "RULE-A", "RULE-B"}
    assert payload["report"]["rules"]["as_of"] == "2026-12-02"


def test_cli_min_per_floor_bounds_are_typed_and_do_not_allocate_by_min(tmp_path):
    from fire_planner.rules.constraints import MAX_FLOOR_MINIMUM
    accepted = _run_two_room_placement(tmp_path, 0.05, min_per_floor=MAX_FLOOR_MINIMUM)
    assert accepted.returncode == 2
    accepted_payload = json.loads(accepted.stdout)
    assert accepted_payload["status"] == "placement_infeasible"
    rejected = _run_two_room_placement(tmp_path, 15, min_per_floor=MAX_FLOOR_MINIMUM + 1)
    assert rejected.returncode == 1
    assert json.loads(rejected.stderr)["code"] == "CONSTRAINT_INVALID"


def test_report_evidence_reconstructs_routes_ids_and_cross_room_portal(tmp_path):
    from math import dist

    first = _run_two_room_placement(tmp_path, 15)
    second = _run_two_room_placement(tmp_path, 15)
    assert first.returncode == second.returncode == 0
    payload = json.loads(first.stdout)
    repeated = json.loads(second.stdout)
    payload["report"].pop("runtime_s")
    repeated["report"].pop("runtime_s")
    assert payload == repeated
    report = json.loads(first.stdout)["report"]
    evidence = report["evidence"]
    assert len(report["report_id"]) == 64 and len(evidence["evidence_id"]) == 64
    assert report["report_id"] == json.loads(first.stdout)["report_id"]
    assert evidence["verification_valid"] is True
    counts = evidence["counts"]
    assert counts["regions"] == 2
    assert counts["required_samples"] == counts["covered_samples"] > 0
    assert counts["uncovered_samples"] == counts["occupied_samples"] == 0
    assert counts["missing_regions"] == counts["all_occupied_regions"] == 0
    outer_coverage = json.loads(first.stdout)["coverage"]
    assert outer_coverage["required"] == counts["required_samples"]
    assert outer_coverage["covered"] == counts["covered_samples"]
    assert outer_coverage["uncovered"] == 0
    assert outer_coverage["occupied"] == 0
    limits = evidence["limits"]
    assert limits["effective_distance_limit_m"] == pytest.approx(15.0)
    assert limits["sampled_coverage"] is True
    assert limits["whole_area_proof"] is False
    assert limits["normative_compliance"] is False
    selected = report["placement"]["selected"]
    selected_by_id = {item["candidate_id"]: item for item in selected}
    devices = {item["candidate_id"]: item for item in evidence["selected_devices"]}
    assert set(devices) == set(selected_by_id)
    for cid, device in devices.items():
        assert device["verified_eligible"] is True
        assert device["x"] == pytest.approx(selected_by_id[cid]["x"])
        assert device["y"] == pytest.approx(selected_by_id[cid]["y"])
        assert device["effective_distance_limit_m"] == pytest.approx(15.0)
        assert device["fire_classes"] == ["A", "B", "C", "D", "E", "F"]
    routes = {route["sample_id"]: route for route in report["routes"]}
    assert routes
    observed_lengths = []
    for region in evidence["regions"]:
        assert region["required_count"] == region["covered_count"]
        assert region["uncovered_count"] == 0
        for sample in region["samples"]:
            assert sample["status"] == "covered"
            witness = sample["witness"]
            assert witness["candidate_id"] in devices
            assert witness["length_m"] <= limits["effective_distance_limit_m"]
            assert witness["selected_room_id"] == devices[witness["candidate_id"]]["room_id"]
            segments = witness["checked_segments"]
            assert segments
            assert sum(segment[2] for segment in segments) == pytest.approx(
                witness["length_m"], abs=1e-9)
            assert all(abs(segment[2] - dist(segment[0], segment[1])) < 1e-9
                       for segment in segments)
            device = devices[witness["candidate_id"]]
            assert tuple(segments[0][0]) == pytest.approx((device["x"], device["y"]))
            assert tuple(segments[-1][1]) == pytest.approx((sample["x"], sample["y"]))
            route = routes[sample["sample_id"]]
            assert route["selected"] == witness["candidate_id"]
            assert route["checked_segments"] == segments
            assert route["length_m"] == pytest.approx(witness["length_m"])
            assert route["room_id"] == sample["room_id"]
            observed_lengths.append(witness["length_m"])
    assert evidence["maximum_checked_qualifying_distance_m"] == pytest.approx(max(observed_lengths))
    critical = evidence["critical_route"]
    assert critical["length_m"] == pytest.approx(max(observed_lengths))
    assert critical["sample_id"] in routes
    cross_room = [route for route in report["routes"]
                  if route["room_id"] != route["selected_room_id"]]
    assert cross_room
    cross = cross_room[0]
    points = [point for segment in cross["checked_segments"] for point in segment[:2]]
    assert any(abs(point[0] - 5.0) < 1e-9 and abs(point[1] - 2.0) < 1e-9 for point in points)


def test_max_distance_meaning_is_reported_and_limits_qualifying_witnesses(tmp_path):
    feasible = _run_two_room_placement(tmp_path, 15)
    assert feasible.returncode == 0
    evidence = json.loads(feasible.stdout)["report"]["evidence"]
    assert evidence["limits"]["effective_distance_limit_m"] == pytest.approx(15.0)
    assert 0 < evidence["maximum_checked_qualifying_distance_m"] <= 15.0
    for region in evidence["regions"]:
        for sample in region["samples"]:
            if sample["witness"]:
                assert sample["witness"]["length_m"] <= 15.0
    tight_dir = tmp_path / "tight"
    tight_dir.mkdir()
    tight = _run_two_room_placement(tight_dir, 0.05)
    tight_payload = json.loads(tight.stdout)
    assert tight.returncode == 2 and tight_payload["status"] == "placement_infeasible"
    tight_evidence = tight_payload["report"]["evidence"]
    assert tight_evidence["limits"]["effective_distance_limit_m"] == pytest.approx(0.05)
    assert tight_evidence["counts"]["covered_samples"] == 0
    assert tight_evidence["counts"]["uncovered_samples"] > 0
    assert tight_evidence["critical_route"] is None
    assert tight_evidence["maximum_checked_qualifying_distance_m"] is None
    assert all(sample["witness"] is None and sample["uncovered_reason"]
               for region in tight_evidence["regions"]
               for sample in region["samples"])


def test_tampered_optimizer_placement_cannot_produce_verified_evidence(tmp_path, monkeypatch, capsys):
    import fire_planner.cli.place_command as command
    from fire_planner.placement import PlacementSolution

    source, review, attributes = _two_room_inputs(tmp_path)
    def tampered(protected, candidates, coverage, **kwargs):
        return PlacementSolution((candidates[0].candidate_id,), (), 1, "exact")
    monkeypatch.setattr(command, "exhaustive_cover", tampered)
    code = command.run_place(source, review=review, metres_per_unit=0.001,
                             attributes_json=attributes, spacing_m=2, max_distance_m=0.05)
    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert code == 2
    assert payload["status"] != "placement_valid"
    assert payload["verification"]["valid"] is False
    evidence = payload["report"]["evidence"]
    assert evidence["verification_valid"] is False
    assert evidence["counts"]["covered_samples"] == 0
    assert evidence["counts"]["uncovered_samples"] > 0
    assert all(sample["witness"] is None
               for region in evidence["regions"] for sample in region["samples"])
    assert payload["report"]["routes"] == []
    assert "EVIDENCE_LIMIT" not in captured.err


def test_evidence_output_limit_fails_closed_before_report_or_export(tmp_path, capsys):
    import fire_planner.cli.place_command as command
    from fire_planner.placement import EvidenceLimits

    source, review, attributes = _two_room_inputs(tmp_path)
    code = command.run_place(
        source, review=review, metres_per_unit=0.001, attributes_json=attributes,
        spacing_m=2, max_distance_m=15, evidence_limits=EvidenceLimits(max_output_bytes=100))
    captured = capsys.readouterr()
    assert code == 1
    assert captured.out == ""
    assert json.loads(captured.err)["code"] == "EVIDENCE_LIMIT"
