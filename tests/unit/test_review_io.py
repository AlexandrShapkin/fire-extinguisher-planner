import json

import pytest

from fire_planner.cad.diagnostics import CadFailure
from fire_planner.geometry.review import GeometryReview, ReviewAction, ReviewDecision
from fire_planner.geometry.review_io import dump_review, load_review


def test_review_json_round_trip_and_deterministic_dump(tmp_path):
    review = GeometryReview(
        "geometry-review-v1", "a" * 64, 2,
        (ReviewDecision("room", "room:aaaaaaaaaaaa:A:0", ReviewAction.CONFIRM,
                        {"ok": True}, "note", "reviewer", "2026-01-01T00:00:00Z"),),
    )
    one, two = tmp_path / "one.json", tmp_path / "two.json"
    dump_review(review, one)
    dump_review(review, two)
    assert one.read_bytes() == two.read_bytes()
    assert load_review(one) == review


@pytest.mark.parametrize("case", ["syntax", "kind", "action", "duplicate"])
def test_invalid_input_is_typed(tmp_path, case):
    decision = {"kind": "room", "candidate_id": "room:r", "action": "confirm"}
    if case in {"kind", "action"}:
        decision[case] = "unknown"
    data = {"schema": "geometry-review-v1", "source_sha256": "a" * 64,
            "base_revision": 0, "decisions": [decision] * (2 if case == "duplicate" else 1)}
    path = tmp_path / "input.json"
    path.write_text("{" if case == "syntax" else json.dumps(data))
    with pytest.raises(CadFailure) as exc:
        load_review(path)
    assert exc.value.code == "REVIEW_INVALID"
