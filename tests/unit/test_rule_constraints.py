from dataclasses import replace
from datetime import date
from types import SimpleNamespace
import pytest
from fire_planner.model.building import RoomAttributes
from fire_planner.placement import (
    CandidatePosition, Coverage, DeviceProfile, PlacementSolution,
    ProtectedRegion, exhaustive_cover, verify_placement,
)
from shapely import box
from test_routing_graph import metric_model

from fire_planner.rules.bundle import (
    AttrEquals, EffectiveInterval, Obligation, Rule, Verification, make_bundle,
)
from fire_planner.rules.constraints import (
    ConstraintProvenance, ConstraintKind, constraints_from_evaluation,
    effective_constraints,
)


TODAY = date(2026, 12, 2)


def _evaluation(rules, bundle, obligations=None):
    obligations = obligations or tuple(
        Obligation("floor_minimum", {"per_floor": r.obligation.value, "total": r.obligation.value}, "count", r.obligation.note)
        if r.obligation.kind == "floor_minimum" else r.obligation for r in rules)
    return SimpleNamespace(
        candidate_obligations=obligations,
        blocked=(),
        trace=tuple({"rule_id": r.rule_id, "obligation": o}
                    for r, o in zip(rules, obligations)),
        bundle_id=bundle.bundle_id,
        bundle_hash=bundle.content_hash,
        as_of=TODAY,
        scope="building",
        attributes=SimpleNamespace(purpose="public", floor_count=1, fire_classes=frozenset()),
    )


def _rule(rule_id, obligation, interval=None):
    return Rule(rule_id, "source", "edition", "p400",
                interval or EffectiveInterval(date(2020, 1, 1)),
                AttrEquals("purpose", "public"), obligation)


def test_verified_bundle_produces_verified_constraints():
    rule = _rule("R1", Obligation("floor_minimum", 2, "count"))
    bundle = make_bundle("v1", "bundle", (rule,), Verification.VERIFIED, "reviewer")
    bridge = constraints_from_evaluation(_evaluation((rule,), bundle), bundle=bundle, as_of=TODAY)
    assert bridge.normative_authorized is True
    assert bridge.constraints[0].provenance is ConstraintProvenance.VERIFIED_RULE
    assert bridge.constraints[0].bundle_hash == bundle.content_hash


def test_unverified_and_expired_are_experimental_with_codes():
    rule = _rule("R1", Obligation("floor_minimum", 2, "count"),
                 EffectiveInterval(date(2020, 1, 1), date(2021, 1, 1)))
    bundle = make_bundle("v1", "bundle", (rule,))
    bridge = constraints_from_evaluation(_evaluation((rule,), bundle), bundle=bundle, as_of=TODAY)
    assert bridge.normative_authorized is False
    assert "BUNDLE_UNVERIFIED" in bridge.rejected
    assert all(c.provenance is ConstraintProvenance.EXPERIMENTAL for c in bridge.constraints)


def test_conflicting_constraints_are_not_authorized():
    rules = (
        _rule("R1", Obligation("floor_minimum", 2, "count")),
        _rule("R2", Obligation("floor_minimum", 3, "count")),
    )
    bundle = make_bundle("v1", "bundle", rules, Verification.VERIFIED, "reviewer")
    bridge = constraints_from_evaluation(_evaluation(rules, bundle), bundle=bundle, as_of=TODAY)
    assert bridge.normative_authorized is True
    effective = effective_constraints(bridge)
    assert effective.normative_authorized is False
    assert "CONSTRAINT_CONFLICT" in effective.rejected
    assert {row.source_rule_id for row in effective.contributors} == {"R1", "R2"}


def test_empty_bundle_is_incomplete():
    bundle = SimpleNamespace(rules=(), content_hash="", verification=Verification.VERIFIED,
                             approved_by="reviewer", bundle_id="bundle")
    evaluation = SimpleNamespace(candidate_obligations=(), trace=())
    bridge = constraints_from_evaluation(evaluation, bundle=bundle, as_of=TODAY)
    assert bridge.rejected == ("BUNDLE_INCOMPLETE",)


@pytest.mark.parametrize("field", ["bundle_id", "bundle_hash", "as_of", "scope"])
def test_missing_evaluation_identity_is_rejected(field):
    rule = _rule("R1", Obligation("floor_minimum", 2, "count"))
    bundle = make_bundle("v1", "bundle", (rule,), Verification.VERIFIED, "reviewer")
    evaluation = _evaluation((rule,), bundle)
    delattr(evaluation, field)
    bridge = constraints_from_evaluation(evaluation, bundle=bundle, as_of=TODAY)
    assert not bridge.normative_authorized
    assert "EVALUATION_IDENTITY_MISSING" in bridge.rejected


@pytest.mark.parametrize("field", ["bundle_id", "bundle_hash", "as_of", "scope"])
def test_mismatched_evaluation_identity_is_rejected(field):
    rule = _rule("R1", Obligation("floor_minimum", 2, "count"))
    bundle = make_bundle("v1", "bundle", (rule,), Verification.VERIFIED, "reviewer")
    evaluation = _evaluation((rule,), bundle)
    setattr(evaluation, field, {"bundle_id": "other", "bundle_hash": "0" * 64,
                                "as_of": date(2025, 1, 1), "scope": "floor"}[field])
    bridge = constraints_from_evaluation(evaluation, bundle=bundle, as_of=TODAY)
    assert not bridge.normative_authorized


def test_fabricated_obligation_and_blocker_are_rejected():
    rule = _rule("R1", Obligation("floor_minimum", 2, "count"))
    bundle = make_bundle("v1", "bundle", (rule,), Verification.VERIFIED, "reviewer")
    evaluation = _evaluation((rule,), bundle, (Obligation("floor_minimum", 99, "count"),))
    evaluation.blocked = (SimpleNamespace(code="INPUT_UNKNOWN"),)
    bridge = constraints_from_evaluation(evaluation, bundle=bundle, as_of=TODAY)
    assert not bridge.normative_authorized
    assert "EVALUATION_OBLIGATION_MISMATCH" in bridge.rejected
    assert "INPUT_UNKNOWN" in bridge.rejected


def test_boolean_exemption_is_not_numeric_constraint():
    rule = _rule("R1", Obligation("exemption", True, None))
    bundle = make_bundle("v1", "bundle", (rule,), Verification.VERIFIED, "reviewer")
    bridge = constraints_from_evaluation(
        _evaluation((rule,), bundle), bundle=bundle, as_of=TODAY)
    assert not bridge.normative_authorized
    assert "BOOLEAN_EXEMPTION_UNSUPPORTED" in bridge.rejected


def test_omitted_candidate_obligation_cannot_authorize():
    rule = _rule("R1", Obligation("floor_minimum", 2, "count"))
    bundle = make_bundle("v1", "bundle", (rule,), Verification.VERIFIED, "reviewer")
    evaluation = _evaluation((rule,), bundle)
    evaluation.candidate_obligations = ()
    evaluation.trace = ()
    bridge = constraints_from_evaluation(evaluation, bundle=bundle, as_of=TODAY)
    assert not bridge.normative_authorized
    assert "EVALUATION_OBLIGATION_SET_MISMATCH" in bridge.rejected


def test_duplicate_trace_row_cannot_collapse_bijection():
    rules = (
        _rule("R1", Obligation("floor_minimum", 2, "count")),
        _rule("R2", Obligation("min_rank", "2A", "rank")),
    )
    bundle = make_bundle("v1", "bundle", rules, Verification.VERIFIED, "reviewer")
    evaluation = _evaluation(rules, bundle)
    evaluation.trace = evaluation.trace + (evaluation.trace[0],)
    bridge = constraints_from_evaluation(evaluation, bundle=bundle, as_of=TODAY)
    assert not bridge.normative_authorized
    assert "EVALUATION_TRACE_INVALID" in bridge.rejected


def test_modified_candidate_is_rejected_even_when_trace_is_modified_together():
    rule = _rule("R1", Obligation("floor_minimum", 2, "count"))
    bundle = make_bundle("v1", "bundle", (rule,), Verification.VERIFIED, "reviewer")
    evaluation = _evaluation((rule,), bundle)
    forged = Obligation("floor_minimum", 99, "count")
    evaluation.candidate_obligations = (forged,)
    evaluation.trace = ({"rule_id": "R1", "obligation": forged},)
    bridge = constraints_from_evaluation(evaluation, bundle=bundle, as_of=TODAY)
    assert not bridge.normative_authorized
    assert "EVALUATION_OBLIGATION_MISMATCH" in bridge.rejected


def test_tampered_materialized_total_is_rejected_in_trace_and_candidate():
    rule = _rule("R1", Obligation("floor_minimum", 2, "count"))
    bundle = make_bundle("v1", "bundle", (rule,), Verification.VERIFIED, "reviewer")
    evaluation = _evaluation((rule,), bundle)
    forged = Obligation("floor_minimum", {"per_floor": 2, "total": 99}, "count")
    evaluation.candidate_obligations = (forged,)
    evaluation.trace = ({"rule_id": "R1", "obligation": forged},)
    bridge = constraints_from_evaluation(evaluation, bundle=bundle, as_of=TODAY)
    assert "EVALUATION_OBLIGATION_MISMATCH" in bridge.rejected
    assert not bridge.normative_authorized


def test_scalar_substitution_cannot_match_materialized_trace_and_candidate():
    rule = _rule("R1", Obligation("floor_minimum", 2, "count"))
    bundle = make_bundle("v1", "bundle", (rule,), Verification.VERIFIED, "reviewer")
    evaluation = _evaluation((rule,), bundle)
    evaluation.attributes = SimpleNamespace(
        purpose="public", floor_count=2, fire_classes=frozenset())
    forged = Obligation("floor_minimum", 2, "count")
    evaluation.candidate_obligations = (forged,)
    evaluation.trace = ({"rule_id": "R1", "obligation": forged},)
    bridge = constraints_from_evaluation(evaluation, bundle=bundle, as_of=TODAY)
    assert "EVALUATION_OBLIGATION_MISMATCH" in bridge.rejected
    assert not bridge.normative_authorized


def test_incompatible_floor_source_unit_fails_closed_through_evaluator_and_bridge():
    from fire_planner.rules.engine import evaluate_room
    rule = _rule("R1", Obligation("floor_minimum", 2, "m"))
    bundle = make_bundle("v1", "bundle", (rule,), Verification.VERIFIED, "reviewer")
    attributes = SimpleNamespace(
        purpose="public", floor_count=1, fire_classes=frozenset())
    evaluation = evaluate_room(None, bundle, attributes, (), as_of=TODAY)
    assert any(item.code == "CONSTRAINT_UNIT_UNSUPPORTED" for item in evaluation.blocked)
    bridge = constraints_from_evaluation(evaluation, bundle=bundle, as_of=TODAY)
    assert not bridge.normative_authorized
    assert "EVALUATION_OBLIGATION_SET_MISMATCH" in bridge.rejected


def test_unexpected_trace_row_is_rejected():
    rule = _rule("R1", Obligation("floor_minimum", 2, "count"))
    bundle = make_bundle("v1", "bundle", (rule,), Verification.VERIFIED, "reviewer")
    evaluation = _evaluation((rule,), bundle)
    evaluation.trace = evaluation.trace + ({"rule_id": "EXTRA", "obligation": rule.obligation},)
    evaluation.candidate_obligations = evaluation.candidate_obligations + (rule.obligation,)
    bridge = constraints_from_evaluation(evaluation, bundle=bundle, as_of=TODAY)
    assert not bridge.normative_authorized
    assert "EVALUATION_RULE_SET_MISMATCH" in bridge.rejected


def test_authoritative_three_per_floor_is_materialized_and_forged_two_rejected():
    rule = _rule("R3", Obligation("floor_minimum", 3, "count"))
    bundle = make_bundle("v3", "bundle", (rule,), Verification.VERIFIED, "reviewer")
    evaluation = _evaluation((rule,), bundle, (Obligation("floor_minimum", {"per_floor": 3, "total": 3}, "count"),))
    bridge = constraints_from_evaluation(evaluation, bundle=bundle, as_of=TODAY)
    assert bridge.normative_authorized is True
    assert bridge.constraints[0].value == 3
    forged = _evaluation((rule,), bundle, (Obligation("floor_minimum", {"per_floor": 2, "total": 2}, "count"),))
    rejected = constraints_from_evaluation(forged, bundle=bundle, as_of=TODAY)
    assert "EVALUATION_OBLIGATION_MISMATCH" in rejected.rejected
    assert rejected.normative_authorized is False


def test_unsupported_rank_constraint_blocks_normative_readiness():
    rule = _rule("RANK", Obligation("min_rank", "2A", "rank"))
    bundle = make_bundle("vr", "bundle", (rule,), Verification.VERIFIED, "reviewer")
    bridge = constraints_from_evaluation(_evaluation((rule,), bundle), bundle=bundle, as_of=TODAY)
    assert "CONSTRAINT_UNSUPPORTED_MIN_RANK" in bridge.rejected
    assert bridge.normative_authorized is False


def test_equivalent_limits_are_deduplicated_but_conflicts_are_rejected():
    rules = (
        _rule("R1", Obligation("floor_minimum", 2, "count")),
        _rule("R2", Obligation("floor_minimum", 2, "count")),
    )
    bundle = make_bundle("v1", "bundle", rules, Verification.VERIFIED, "reviewer")
    bridge = constraints_from_evaluation(_evaluation(rules, bundle), bundle=bundle, as_of=TODAY)
    assert bridge.normative_authorized is True
    assert len(bridge.constraints) == 2
    effective = effective_constraints(bridge)
    assert len(effective.constraints) == 1
    assert effective.deduplicated == ("R2:MIN_PER_FLOOR",)
    conflicting = (
        _rule("R1", Obligation("floor_minimum", 2, "count")),
        _rule("R2", Obligation("floor_minimum", 3, "count")),
    )
    bundle = make_bundle("v1", "bundle", conflicting, Verification.VERIFIED, "reviewer")
    bridge = constraints_from_evaluation(_evaluation(conflicting, bundle), bundle=bundle, as_of=TODAY)
    effective = effective_constraints(bridge)
    assert "CONSTRAINT_CONFLICT" in effective.rejected
    assert {row.source_rule_id for row in effective.contributors} == {"R1", "R2"}


def test_differing_distance_limits_are_rejected():
    rules = (
        _rule("D1", Obligation("max_distance", 10, "m")),
        _rule("D2", Obligation("max_distance", 20, "m")),
    )
    bundle = make_bundle("v1", "bundle", rules, Verification.VERIFIED, "reviewer")
    bridge = constraints_from_evaluation(_evaluation(rules, bundle), bundle=bundle, as_of=TODAY)
    effective = effective_constraints(bridge)
    assert "CONSTRAINT_CONFLICT" in effective.rejected
    assert {row.source_rule_id for row in effective.contributors} == {"D1", "D2"}


@pytest.mark.parametrize("value", [True, False])
def test_materialized_floor_boolean_is_rejected_before_binding(value):
    rule = _rule("R1", Obligation("floor_minimum", 0, "count"))
    bundle = make_bundle("v1", "bundle", (rule,), Verification.VERIFIED, "reviewer")
    forged = _evaluation((rule,), bundle, (
        Obligation("floor_minimum", {"per_floor": value, "total": 0}, "count"),))
    bridge = constraints_from_evaluation(forged, bundle=bundle, as_of=TODAY)
    assert "EVALUATION_OBLIGATION_MISMATCH" in bridge.rejected
    assert not bridge.normative_authorized


@pytest.mark.parametrize("value", [True, False])
def test_trace_only_boolean_substitution_is_rejected(value):
    rule = _rule("R1", Obligation("floor_minimum", 1, "count"))
    bundle = make_bundle("v1", "bundle", (rule,), Verification.VERIFIED, "reviewer")
    evaluation = _evaluation((rule,), bundle)
    evaluation.trace = ({"rule_id": "R1",
                         "obligation": Obligation("floor_minimum", value, "count")},)
    bridge = constraints_from_evaluation(evaluation, bundle=bundle, as_of=TODAY)
    assert "EVALUATION_OBLIGATION_MISMATCH" in bridge.rejected
    assert not bridge.normative_authorized


@pytest.mark.parametrize(
    ("first_unit", "second_unit"),
    [("count", "m"), ("m", "count")],
)
def test_incompatible_units_rejected_in_both_orders(first_unit, second_unit):
    interval = EffectiveInterval(date(2020, 1, 1))
    def row(unit):
        return SimpleNamespace(
            kind=ConstraintKind.MIN_PER_FLOOR, value=1, unit=unit,
            scope="building", constraint_id="R", source_rule_id="R",
            bundle_id="bundle", bundle_hash="0" * 64, effective=interval,
            verification=Verification.VERIFIED,
            provenance=ConstraintProvenance.VERIFIED_RULE,
        )
    rows = (
        row(first_unit), row(second_unit),
    )
    effective = effective_constraints(rows)
    assert "CONSTRAINT_UNIT_UNSUPPORTED" in effective.rejected


def test_zero_explicit_minimum_is_canonical_noop():
    effective = effective_constraints((), explicit_min=0)
    assert effective.min_per_floor == 0
    assert effective.constraints == ()


def test_positive_integral_float_bridge_reaches_real_optimizer_and_verifier():
    rule = _rule("R1", Obligation("floor_minimum", 1.0, "count"))
    bundle = make_bundle("v1", "bundle", (rule,), Verification.VERIFIED, "reviewer")
    bridge = constraints_from_evaluation(_evaluation((rule,), bundle), bundle=bundle, as_of=TODAY)
    assert bridge.normative_authorized
    assert bridge.constraints[0].value == 1
    constraints = effective_constraints(bridge)
    model = metric_model((box(0, 0, 4, 4),))
    model = replace(model, rooms=(replace(model.rooms[0], attributes=RoomAttributes(("A",))),))
    candidate = CandidatePosition("c", (1, 1), "0", True)
    region = ProtectedRegion("r", "0", ((1, 1),), True, "A")
    coverage = Coverage((("c", "r", True),))
    solution = exhaustive_cover((region,), (candidate,), coverage, constraints=constraints)
    report = verify_placement(
        solution, model=model,
        profile=DeviceProfile("p", "extinguisher", 30, 1.5, frozenset({"A"}), "1A"),
        candidates=(candidate,), protected=(region,), constraints=constraints,
    )
    assert solution.selected == ("c",)
    assert report.valid


def test_floor_minimum_bound_is_inclusive_and_overflow_is_typed():
    from fire_planner.rules.constraints import MAX_FLOOR_MINIMUM, normalize_floor_minimum

    assert normalize_floor_minimum(MAX_FLOOR_MINIMUM) == MAX_FLOOR_MINIMUM
    with pytest.raises(ValueError, match="CONSTRAINT_INVALID"):
        normalize_floor_minimum(MAX_FLOOR_MINIMUM + 1)
    with pytest.raises(ValueError, match="CONSTRAINT_INVALID"):
        normalize_floor_minimum(10**400)


def test_huge_evaluator_obligation_fails_closed_through_bridge():
    from fire_planner.rules.engine import evaluate_room
    from fire_planner.rules.constraints import constraints_from_evaluation

    rule = _rule("R-HUGE", Obligation("floor_minimum", 10**400, "count"))
    bundle = make_bundle("v1", "bundle", (rule,), Verification.VERIFIED, "reviewer")
    attributes = SimpleNamespace(purpose="public", floor_count=1, fire_classes=frozenset())
    evaluation = evaluate_room(None, bundle, attributes, (), as_of=TODAY)
    bridge = constraints_from_evaluation(evaluation, bundle=bundle, as_of=TODAY)
    assert "CONSTRAINT_INVALID" in bridge.rejected
    assert not bridge.normative_authorized


def test_tied_dedup_permutations_preserve_complete_provenance_json():
    import itertools
    import json
    from datetime import date
    from fire_planner.rules.constraints import (
        ConstraintBridge, ConstraintKind, ConstraintProvenance,
        PlacementConstraint, effective_constraints,
    )
    from fire_planner.rules.bundle import EffectiveInterval

    def row(suffix, verification, start, end):
        return PlacementConstraint(
            "same-id", ConstraintKind.MIN_PER_FLOOR, 2, "count", "building",
            "same-rule", "same-bundle", "a" * 64,
            EffectiveInterval(start, end), verification, ConstraintProvenance.EXPERIMENTAL)

    rows = (row("a", Verification.VERIFIED, date(2024, 1, 1), date(2025, 1, 1)),
            row("b", Verification.UNVERIFIED, date(2023, 1, 1), date(2026, 1, 1)))
    reports = []
    for permutation in itertools.permutations(rows):
        effective = effective_constraints(
            ConstraintBridge(permutation, (), True, as_of=TODAY))
        reports.append(json.dumps({
            "applied": [c.constraint_id for c in effective.constraints],
            "deduplicated": list(effective.deduplicated),
            "rejected": list(effective.rejected),
            "provenance": [
                {"verification": c.verification.value,
                 "start": c.effective.start.isoformat(),
                 "end": c.effective.end.isoformat(),
                 "provenance": c.provenance.value}
                for c in effective.constraints
            ],
        }, sort_keys=True))
    assert reports[0] == reports[1]
    report = json.loads(reports[0])
    assert report["applied"] == ["same-id"]
    assert report["deduplicated"] == ["same-id"]
    assert report["rejected"] == []
    assert report["provenance"][0]["verification"] == Verification.VERIFIED.value
    assert report["provenance"][0]["start"] == "2024-01-01"


def test_equivalent_rows_retain_all_contributors_and_any_non_authoritative_row_blocks_auth():
    from fire_planner.rules.constraints import ConstraintBridge, ConstraintKind, PlacementConstraint, effective_constraints
    interval = EffectiveInterval(date(2020, 1, 1), date(2030, 1, 1))
    verified = PlacementConstraint(
        "same-id", ConstraintKind.MIN_PER_FLOOR, 2, "count", "building", "rule-v",
        "bundle-v", "a" * 64, interval, Verification.VERIFIED,
        ConstraintProvenance.VERIFIED_RULE)
    experimental = PlacementConstraint(
        "same-id", ConstraintKind.MIN_PER_FLOOR, 2, "count", "building", "rule-e",
        "bundle-e", "b" * 64, interval, Verification.UNVERIFIED,
        ConstraintProvenance.EXPERIMENTAL)
    effective = effective_constraints(
        ConstraintBridge((experimental, verified), (), True))
    assert effective.normative_authorized is False
    assert len(effective.constraints) == 1
    assert len(effective.contributors) == 2
    assert {row.source_rule_id for row in effective.contributors} == {"rule-v", "rule-e"}
    assert [row.source_rule_id for row in effective.contributors] == ["rule-v", "rule-e"]


def test_authority_requires_explicit_date_and_every_contributor_to_be_effective():
    from fire_planner.rules.constraints import (
        ConstraintBridge, ConstraintKind, ConstraintProvenance, PlacementConstraint,
        effective_constraints,
    )
    interval = EffectiveInterval(date(2020, 1, 1), date(2025, 1, 1))
    row = PlacementConstraint(
        "r", ConstraintKind.MIN_PER_FLOOR, 1, "count", "building", "r",
        "bundle", "a" * 64, interval, Verification.VERIFIED,
        ConstraintProvenance.VERIFIED_RULE)
    assert not effective_constraints(ConstraintBridge((row,), (), True)).normative_authorized
    expired = effective_constraints(ConstraintBridge(
        (row,), (), True, as_of=date(2026, 1, 1)))
    assert not expired.normative_authorized
    current = effective_constraints(ConstraintBridge(
        (row,), (), True, as_of=date(2024, 1, 1)))
    assert current.normative_authorized


def test_conflict_permutations_are_deterministic_and_keep_every_expiring_contributor():
    import itertools
    from fire_planner.rules.constraints import ConstraintBridge, PlacementConstraint
    interval = EffectiveInterval(date(2020, 1, 1), date(2030, 1, 1))
    rows = tuple(
        PlacementConstraint(
            rule_id, ConstraintKind.MIN_PER_FLOOR, value, "count", "building",
            rule_id, "bundle", "a" * 64, interval, Verification.VERIFIED,
            ConstraintProvenance.VERIFIED_RULE)
        for rule_id, value in (("rule-a", 1), ("rule-b", 2))
    )
    snapshots = []
    for permutation in itertools.permutations(rows):
        effective = effective_constraints(
            ConstraintBridge(permutation, (), True, as_of=TODAY))
        snapshots.append((
            tuple(c.constraint_id for c in effective.constraints),
            tuple(c.source_rule_id for c in effective.contributors),
            effective.rejected,
            effective.normative_authorized,
        ))
    assert snapshots[0] == snapshots[1]
    assert snapshots[0][0] == ()
    assert snapshots[0][1] == ("rule-a", "rule-b")
    assert snapshots[0][2] == ("CONSTRAINT_CONFLICT",)
    assert snapshots[0][3] is False


def test_mixed_duplicate_and_conflict_groups_keep_rejected_evidence_separate():
    import itertools
    from fire_planner.rules.constraints import ConstraintBridge, PlacementConstraint
    interval = EffectiveInterval(date(2020, 1, 1), date(2030, 1, 1))
    rows = tuple(
        PlacementConstraint(
            rule_id, kind, value, ("count" if kind is ConstraintKind.MIN_PER_FLOOR else "m"),
            "building", rule_id, "bundle",
            "a" * 64, interval, Verification.VERIFIED,
            ConstraintProvenance.VERIFIED_RULE)
        for rule_id, kind, value in (
            ("accepted-a", ConstraintKind.MIN_PER_FLOOR, 1),
            ("accepted-b", ConstraintKind.MIN_PER_FLOOR, 1),
            ("rejected-a", ConstraintKind.MAX_DISTANCE, 10),
            ("rejected-b", ConstraintKind.MAX_DISTANCE, 20),
        )
    )
    results = []
    for permutation in itertools.permutations(rows):
        effective = effective_constraints(
            ConstraintBridge(permutation, (), True, as_of=TODAY))
        results.append(effective)
    assert all(result.constraints[0].constraint_id == "accepted-a" for result in results)
    assert all(result.deduplicated == ("accepted-b",) for result in results)
    assert all(tuple(row.constraint_id for row in result.rejected_contributors) ==
               ("rejected-a", "rejected-b") for result in results)
    assert all(result.normative_authorized is False for result in results)


def test_duplicate_expiry_permutations_keep_all_contributors_and_block_authority():
    import itertools
    from fire_planner.rules.constraints import ConstraintBridge, PlacementConstraint
    rows = tuple(
        PlacementConstraint(
            rule_id, ConstraintKind.MIN_PER_FLOOR, 1, "count", "building",
            rule_id, "bundle", "a" * 64,
            EffectiveInterval(start, end), Verification.VERIFIED,
            ConstraintProvenance.VERIFIED_RULE)
        for rule_id, start, end in (
            ("current", date(2020, 1, 1), date(2030, 1, 1)),
            ("expired", date(2010, 1, 1), date(2025, 1, 1)),
        )
    )
    snapshots = []
    for permutation in itertools.permutations(rows):
        effective = effective_constraints(
            ConstraintBridge(permutation, (), True, as_of=TODAY))
        snapshots.append((
            tuple(c.constraint_id for c in effective.constraints),
            tuple(c.source_rule_id for c in effective.contributors),
            effective.normative_authorized,
        ))
    assert snapshots[0] == snapshots[1]
    assert snapshots[0][0] == ("current",)
    assert snapshots[0][1] == ("current", "expired")
    assert snapshots[0][2] is False


def test_explicit_minimum_conflict_is_rejected_before_acceptance_or_deduplication():
    from datetime import date
    from fire_planner.rules.bundle import EffectiveInterval, Verification
    from fire_planner.rules.constraints import (
        ConstraintBridge, ConstraintKind, ConstraintProvenance, PlacementConstraint,
        effective_constraints,
    )

    rule = PlacementConstraint(
        "rule:min", ConstraintKind.MIN_PER_FLOOR, 2, "count", "building", "RULE-1",
        "bundle", "a" * 64, EffectiveInterval(date(2020, 1, 1), date(2030, 1, 1)),
        Verification.VERIFIED, ConstraintProvenance.VERIFIED_RULE)
    effective = effective_constraints(
        ConstraintBridge((rule,), (), True, as_of=date(2026, 12, 2)),
        explicit_min=1)
    assert effective.constraints == ()
    assert effective.min_per_floor is None
    assert effective.deduplicated == ()
    assert effective.rejected == ("CONSTRAINT_CONFLICT",)
    assert [(row.constraint_id, row.value, row.provenance.value)
            for row in effective.rejected_contributors] == [
                ("rule:min", 2, "VERIFIED_RULE"),
                ("cli:min_per_floor", 1, "EXPLICIT_CLI"),
            ]
