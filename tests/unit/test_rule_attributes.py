import pytest
from fire_planner.rules.attributes import RoomFireAttributes


def test_unknowns_are_explicit():
    a = RoomFireAttributes(frozenset())
    assert a.as_mapping()["area_m2"] is None


def test_invalid_area_rejected():
    with pytest.raises(ValueError):
        RoomFireAttributes(frozenset(), area_m2=0)
