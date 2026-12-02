from dataclasses import replace
from itertools import permutations

import pytest

from fire_planner.cad.diagnostics import CadFailure
from fire_planner.geometry.candidates import identify_proposal
from fire_planner.geometry.doors import DoorCandidate
from fire_planner.geometry.raw_types import RoomCandidate, ReviewState
from fire_planner.geometry.review import GeometryReview, ReviewAction, ReviewDecision, apply_review


SHA = "a" * 64
SQUARE = ((0, 0), (2, 0), (2, 2), (0, 2), (0, 0))
HOLE = ((0.5, 0.5), (1, 0.5), (1, 1), (0.5, 1), (0.5, 0.5))


def proposal(holes=()):
    shell = ((0, 0), (3, 0), (3, 3), (0, 3), (0, 0))
    room = RoomCandidate(shell, 9 - (0.25 if holes else 0), (), ReviewState.PROPOSED, holes)
    door = DoorCandidate((0, 0), (1, 0), 1, (), ReviewState.PROPOSED)
    return identify_proposal(rooms=(room,), doors=(door,), walls=(), obstacles=(),
                             unresolved_loops=(), source_sha256=SHA, sheet_ref="A")


def review(*decisions):
    return GeometryReview("geometry-review-v1", SHA, 0, decisions)


def decide(kind, action, payload=None):
    return ReviewDecision(kind, f"{kind}:aaaaaaaaaaaa:A:0", ReviewAction(action), payload)


@pytest.mark.parametrize(("action", "expected"), [(None, False), ("confirm", True), ("reject", False)])
def test_review_door_traversability(action, expected):
    decisions = (decide("door", action),) if action else ()
    result = apply_review(proposal(), review(*decisions))
    door, = result.doors
    assert door.traversable is expected
    assert result.rejected_ids == (("door:aaaaaaaaaaaa:A:0",) if action == "reject" else ())


def test_confirm_and_reject_room():
    p = proposal()
    confirmed = apply_review(p, review(decide("room", "confirm")))
    assert confirmed.rooms == (replace(p.rooms[0].value, review_state=ReviewState.CONFIRMED),)
    rejected = apply_review(p, review(decide("room", "reject")))
    assert rejected.rooms == ()
    assert rejected.rejected_ids == ("room:aaaaaaaaaaaa:A:0",)


@pytest.mark.parametrize(("holes", "area"), [((), 4), ((HOLE,), 3.75)])
def test_correct_room_preserves_holes_and_recomputes_area(holes, area):
    room, = apply_review(proposal(holes), review(decide("room", "correct", {"loop": SQUARE}))).rooms
    assert (room.loop, room.holes, room.area_source_units) == (SQUARE, holes, area)


def test_bow_tie_correction_is_atomic():
    p = proposal()
    bow = ((0, 0), (2, 2), (0, 2), (2, 0), (0, 0))
    with pytest.raises(CadFailure) as exc:
        apply_review(p, review(decide("door", "confirm"), decide("room", "correct", {"loop": bow})))
    assert exc.value.code == "REVIEW_INVALID_CORRECTION"
    assert p == proposal()


@pytest.mark.parametrize(("invalid", "code"), [
    (replace(review(), base_revision=1), "REVIEW_STALE"),
    (replace(review(), source_sha256="b" * 64), "REVIEW_SOURCE_MISMATCH"),
    (review(decide("room", "confirm"), decide("room", "reject")), "REVIEW_DUPLICATE_DECISION"),
])
def test_invalid_review(invalid, code):
    with pytest.raises(CadFailure) as exc:
        apply_review(proposal(), invalid)
    assert exc.value.code == code


def test_review_cannot_be_applied_to_reviewed_geometry():
    p = proposal()
    reviewed = apply_review(p, review())
    with pytest.raises(CadFailure) as exc:
        apply_review(reviewed, review())
    assert exc.value.code == "REVIEW_ALREADY_APPLIED"


def test_same_review_is_idempotent_for_same_proposal():
    p = proposal()
    r = review(decide("room", "confirm"))
    assert apply_review(p, r) == apply_review(p, r)


def test_unknown_diagnostic_and_decision_permutations():
    unknown = ReviewDecision("room", "room:absent", ReviewAction.CONFIRM)
    decisions = (unknown, decide("door", "confirm"), decide("room", "reject"))
    p = proposal()
    result = apply_review(p, review(*decisions))
    assert result.revision == 1 and not result.rooms and result.doors[0].traversable
    assert [(d.code, d.entity_refs) for d in result.diagnostics] == [("CANDIDATE_UNKNOWN", ("room:absent",))]
    assert all(apply_review(p, review(*order)) == result for order in permutations(decisions))


def test_review_decision_is_immutable():
    decision = ReviewDecision("room", "room:x:A:0", ReviewAction.CONFIRM)
    assert decision.action is ReviewAction.CONFIRM
    try:
        decision.action = ReviewAction.REJECT
    except AttributeError:
        pass
    else:
        raise AssertionError("decision was mutable")


def test_review_has_explicit_schema_fields():
    review = GeometryReview("geometry-review-v1", "a" * 64, 0, ())
    assert review.base_revision == 0
