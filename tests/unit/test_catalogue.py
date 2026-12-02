import pytest
from fire_planner.cad.diagnostics import CadFailure
from fire_planner.rules.catalogue import parse_rank, rank_satisfies


def test_rank_compatibility():
    assert rank_satisfies("2A", "3A")
    assert not rank_satisfies("3A", "2A")


def test_malformed_rank_is_typed_failure():
    with pytest.raises(CadFailure):
        parse_rank("bad")
