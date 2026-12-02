from datetime import date
from fire_planner.rules.attributes import RoomFireAttributes
from fire_planner.rules.engine import candidate_ppr1479_bundle
from fire_planner.rules.applicability import evaluate_applicability


def test_missing_attributes_block():
    result = evaluate_applicability(candidate_ppr1479_bundle(),
                                    RoomFireAttributes(frozenset()),
                                    as_of=date(2026, 12, 2))
    assert any(x.code == "MISSING_ATTRIBUTE" for x in result.blocked)
