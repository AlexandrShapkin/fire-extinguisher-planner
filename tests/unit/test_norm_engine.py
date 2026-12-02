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
