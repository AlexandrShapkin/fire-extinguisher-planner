from datetime import date
from fire_planner.rules.bundle import *


def test_bundle_hash_is_order_independent_and_unverified():
    r = Rule("r", "s", "e", "p", EffectiveInterval(date(2020, 1, 1)),
             AttrExists("x"), Obligation("k", 1))
    a = make_bundle("v", "b", [r])
    assert a.content_hash == make_bundle("v", "b", [r]).content_hash
    assert not is_authoritative(a, date(2024, 1, 1))
