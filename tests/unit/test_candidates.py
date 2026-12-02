import pytest

from fire_planner.cad.diagnostics import CadFailure
from fire_planner.geometry.candidates import candidate_id


def test_candidate_id_is_stable_and_sanitizes_sheet():
    sha = "a" * 64
    assert candidate_id("room", sha, "Лист 1/2", 3) == "room:aaaaaaaaaaaa:_1_2:3"
    assert candidate_id("room", sha, "Лист 1/2", 3) == candidate_id("room", sha, "Лист 1/2", 3)


def test_candidate_id_changes_with_source():
    assert candidate_id("wall", "a" * 64, "A", 0) != candidate_id("wall", "b" * 64, "A", 0)


def test_distinct_kinds_and_empty_sheet_fallback():
    kinds = ("room", "wall", "door", "obstacle")
    assert [candidate_id(k, "a" * 64, "", 2) for k in kinds] == [
        f"{k}:aaaaaaaaaaaa:sheet:2" for k in kinds]


@pytest.mark.parametrize("index", [-1, 0.5, True])
def test_invalid_candidate_index(index):
    with pytest.raises(CadFailure) as exc:
        candidate_id("room", "a" * 64, "A", index)
    assert exc.value.code == "CANDIDATE_INVALID"


@pytest.mark.parametrize("sha", ["a" * 63, "g" * 64, "A" * 64])
def test_invalid_candidate_hash(sha):
    with pytest.raises(CadFailure) as exc:
        candidate_id("room", sha, "A", 0)
    assert exc.value.code == "CANDIDATE_INVALID"
