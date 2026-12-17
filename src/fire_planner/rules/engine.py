"""Deterministic evaluator for explicitly labelled, unverified candidate rules."""
from dataclasses import dataclass
from datetime import date

from .applicability import evaluate_applicability, BlockedRule
from .attributes import FireClass
from .bundle import (All, AttrAtLeast, AttrAtMost, AttrEquals, AttrHasAny, Not,
                     EffectiveInterval, Obligation, Rule, RuleBundle, Verification,
                     is_authoritative, make_bundle)
from .catalogue import compatible_models
from .constraints import materialize_obligation

# PPR No. 1479, clause 2 (as amended by Government Resolution No. 1680 of
# 2026-12-05, official publication 2026-12-07, effective 2026-12-15), is in
# force through 2028-09-01 inclusive. EffectiveInterval uses half-open
# [start, end) semantics, so the exclusive boundary is 2028-09-02. This is
# validity metadata only: the candidate rules remain UNVERIFIED and
# compliance is never authorized by this module.
CANDIDATE_TERM_END = date(2028, 9, 2)
_CANDIDATE_DATE = date(2025, 1, 1)


def candidate_ppr1479_bundle() -> RuleBundle:
    """Documentation-only candidate data pending independent verification."""
    interval = EffectiveInterval(_CANDIDATE_DATE, CANDIDATE_TERM_END)
    rules = (
        Rule("NORM-EX-01", "PPR1479-2025", "2025", "app1", interval,
             All((AttrEquals("purpose", "public"), AttrHasAny("fire_classes", frozenset({FireClass.A})))),
             Obligation("min_rank", "2A", "rank", "CANDIDATE")),
        Rule("NORM-EX-02", "PPR1479-2025", "2025", "app1", interval,
             All((AttrEquals("purpose", "production"), AttrEquals("category", "B1"),
                  AttrHasAny("fire_classes", frozenset({FireClass.A})))),
             Obligation("min_rank", "3A", "rank", "CANDIDATE")),
        Rule("NORM-EX-03", "PPR1479-2025", "2025", "app1", interval,
             All((AttrEquals("purpose", "public"), AttrHasAny("fire_classes", frozenset({FireClass.B})))),
             Obligation("min_rank", "55B", "rank", "CANDIDATE")),
        Rule("NORM-EX-04", "PPR1479-2025", "2025", "p400", interval,
             All((AttrEquals("purpose", "public"), AttrAtLeast("floor_count", 1))),
             Obligation("floor_minimum", 2, "per_floor", "CANDIDATE")),
        Rule("NORM-EX-05", "PPR1479-2025", "2025", "p401", interval,
             All((AttrEquals("category", "D"), AttrAtMost("area_m2", 100.0))),
             Obligation("exemption", True, None, "CANDIDATE")),
        Rule("NORM-EX-06", "PPR1479-2025", "2025", "p401", interval,
             All((AttrEquals("category", "D"), Not(AttrAtMost("area_m2", 100.0)))),
             Obligation("exemption", False, None, "CANDIDATE")),
        Rule("NORM-EX-07", "PPR1479-2025", "2025", "p405", interval,
             AttrEquals("aupt", True),
             Obligation("aupt_half", 0.5, "factor", "CANDIDATE; ROUNDING_REQUIRES_REVIEW when odd")),
    )
    return make_bundle("candidate-v1", "ppr1479-candidate-2025", rules,
                       Verification.UNVERIFIED)


@dataclass(frozen=True)
class RoomEvaluation:
    conclusions: tuple[str, ...]
    candidate_obligations: tuple[Obligation, ...]
    blocked: tuple[BlockedRule, ...]
    compliance_authorized: bool
    trace: tuple[dict, ...]
    bundle_id: str | None = None
    bundle_hash: str | None = None
    as_of: date | None = None
    scope: str = "building"
    attributes: object | None = None


def evaluate_room(model, bundle, attributes, catalogue, *, as_of: date) -> RoomEvaluation:
    result = evaluate_applicability(bundle, attributes, as_of=as_of)
    obligations, trace = [], []
    blocked = list(result.blocked)
    for rule in result.applicable:
        obligation = rule.obligation
        if obligation.kind == "floor_minimum":
            try:
                obligation = materialize_obligation(obligation, attributes)
            except (TypeError, ValueError) as exc:
                blocked.append(BlockedRule(rule.rule_id, str(exc), "Rule obligation is invalid"))
                continue
        elif obligation.kind == "aupt_half":
            base = model if isinstance(model, (int, float)) else getattr(model, "base_quantity", None)
            if base is not None:
                note = "CANDIDATE" + ("; ROUNDING_REQUIRES_REVIEW" if base % 2 else "")
                obligation = Obligation("aupt_half", base / 2, "count", note)
        matches = ()
        if obligation.kind == "min_rank" and attributes.fire_classes:
            matches = compatible_models(catalogue, obligation.value,
                                        frozenset(str(c) for c in attributes.fire_classes))
        obligations.append(obligation)
        trace.append({"rule_id": rule.rule_id, "condition": rule.condition,
                      "obligation": obligation, "catalog_matches": matches})
    if not is_authoritative(bundle, as_of):
        blocked.append(BlockedRule("", "RULESET_UNVERIFIED",
                                   "Rule bundle is not independently verified"))
    return RoomEvaluation((), tuple(obligations), tuple(blocked),
                          is_authoritative(bundle, as_of) and not blocked, tuple(trace),
                          bundle.bundle_id, bundle.content_hash, as_of, "building", attributes)
