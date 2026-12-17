from datetime import date
from fire_planner.rules.attributes import RoomFireAttributes, FireClass
from fire_planner.rules.engine import candidate_ppr1479_bundle, evaluate_room


def test_candidate_never_authorizes():
    attrs = RoomFireAttributes(frozenset({FireClass.A}), purpose="public")
    result = evaluate_room(None, candidate_ppr1479_bundle(), attrs, (),
                           as_of=date(2026, 12, 2))
    assert any(x.value == "2A" for x in result.candidate_obligations)
    assert not result.compliance_authorized
    assert any(x.code == "RULESET_UNVERIFIED" for x in result.blocked)


def test_candidate_term_metadata_honours_inclusive_2028_09_01_and_fails_closed():
    from fire_planner.rules.constraints import constraints_from_evaluation
    from fire_planner.rules.engine import CANDIDATE_TERM_END
    from fire_planner.rules.bundle import EffectiveInterval

    attrs = RoomFireAttributes(frozenset({FireClass.A}), purpose="public")
    assert EffectiveInterval(date(2025, 1, 1), CANDIDATE_TERM_END).covers(
        date(2028, 9, 1))
    result_last_day = evaluate_room(None, candidate_ppr1479_bundle(), attrs, (),
                                    as_of=date(2028, 9, 1))
    assert any(x.value == "2A" for x in result_last_day.candidate_obligations)
    assert not result_last_day.compliance_authorized
    result_after = evaluate_room(None, candidate_ppr1479_bundle(), attrs, (),
                                 as_of=date(2028, 9, 2))
    assert result_after.candidate_obligations == ()
    assert not result_after.compliance_authorized
    assert any(x.code == "RULE_NOT_IN_FORCE" for x in result_after.blocked)
    bridge = constraints_from_evaluation(
        result_after, bundle=candidate_ppr1479_bundle(), as_of=date(2028, 9, 2))
    assert not bridge.normative_authorized
    assert "BUNDLE_EXPIRED" in bridge.rejected
