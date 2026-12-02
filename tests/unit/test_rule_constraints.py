from dataclasses import replace
from datetime import date
from types import SimpleNamespace

from fire_planner.rules.bundle import (
    AttrEquals, EffectiveInterval, Obligation, Rule, Verification, make_bundle,
)
from fire_planner.rules.constraints import (
    ConstraintProvenance, constraints_from_evaluation,
)


TODAY = date(2026, 12, 2)


def _evaluation(rules, obligations=None):
    obligations = obligations or tuple(r.obligation for r in rules)
    return SimpleNamespace(
        candidate_obligations=obligations,
        trace=tuple({"rule_id": r.rule_id} for r in rules),
    )


def _rule(rule_id, obligation, interval=None):
    return Rule(rule_id, "source", "edition", "p400",
                interval or EffectiveInterval(date(2020, 1, 1)),
                AttrEquals("purpose", "public"), obligation)


def test_verified_bundle_produces_verified_constraints():
    rule = _rule("R1", Obligation("floor_minimum", 2, "count"))
    bundle = make_bundle("v1", "bundle", (rule,), Verification.VERIFIED, "reviewer")
    bridge = constraints_from_evaluation(_evaluation((rule,)), bundle=bundle, as_of=TODAY)
    assert bridge.normative_authorized is True
    assert bridge.constraints[0].provenance is ConstraintProvenance.VERIFIED_RULE
    assert bridge.constraints[0].bundle_hash == bundle.content_hash


def test_unverified_and_expired_are_experimental_with_codes():
    rule = _rule("R1", Obligation("floor_minimum", 2, "count"),
                 EffectiveInterval(date(2020, 1, 1), date(2021, 1, 1)))
    bundle = make_bundle("v1", "bundle", (rule,))
    bridge = constraints_from_evaluation(_evaluation((rule,)), bundle=bundle, as_of=TODAY)
    assert bridge.normative_authorized is False
    assert "BUNDLE_UNVERIFIED" in bridge.rejected
    assert all(c.provenance is ConstraintProvenance.EXPERIMENTAL for c in bridge.constraints)


def test_conflicting_constraints_are_not_authorized():
    rules = (
        _rule("R1", Obligation("floor_minimum", 2, "count")),
        _rule("R2", Obligation("floor_minimum", 3, "count")),
    )
    bundle = make_bundle("v1", "bundle", rules, Verification.VERIFIED, "reviewer")
    bridge = constraints_from_evaluation(_evaluation(rules), bundle=bundle, as_of=TODAY)
    assert bridge.normative_authorized is False
    assert "CONSTRAINT_CONFLICT" in bridge.rejected
    assert all(c.provenance is ConstraintProvenance.EXPERIMENTAL for c in bridge.constraints)


def test_empty_bundle_is_incomplete():
    bundle = SimpleNamespace(rules=(), content_hash="", verification=Verification.VERIFIED,
                             approved_by="reviewer", bundle_id="bundle")
    evaluation = SimpleNamespace(candidate_obligations=(), trace=())
    bridge = constraints_from_evaluation(evaluation, bundle=bundle, as_of=TODAY)
    assert bridge.rejected == ("BUNDLE_INCOMPLETE",)
