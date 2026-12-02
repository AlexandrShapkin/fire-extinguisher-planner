from itertools import permutations

import pytest
from fire_planner.cad.manual_scale import manual_evidence
from fire_planner.cad.scale_resolver import resolve_scale
from fire_planner.cad.scale_types import ScaleEvidence, ScaleState

def test_scale_ex_01_confirmed_segment():
    e=manual_evidence("model/1:100",(0,0),(300,0),6.0)
    r=resolve_scale(None,(e,),relative_tolerance=.01)
    assert r.state is ScaleState.CONFIRMED and r.metres_per_unit == pytest.approx(.02)
    assert r.metres_per_unit == 6/300
def test_scale_ex_02_unknown_units():
    r=resolve_scale(None,(),relative_tolerance=.01)
    assert r.state is ScaleState.UNKNOWN and r.metres_per_unit is None
    assert any(d.code=="SCALE_UNKNOWN" for d in r.diagnostics)
def test_header_and_conflict():
    assert resolve_scale(4,(),relative_tolerance=.01).state is ScaleState.HINT
    e=ScaleEvidence("x",10,1,"cad",True)
    assert resolve_scale(4,(e,),relative_tolerance=.01).state is ScaleState.CONFLICT
def test_two_witnesses_and_duplicate():
    a=ScaleEvidence("a",1,.02,"cad",True); b=ScaleEvidence("b",1,.02,"cad",True)
    assert resolve_scale(None,(a,b),relative_tolerance=.01).state is ScaleState.CONFIRMED
    assert resolve_scale(None,(a,ScaleEvidence("a",2,.04,"cad",True)),relative_tolerance=.01).state is ScaleState.HINT


def test_consistent_witnesses_conflict_with_header():
    e = tuple(ScaleEvidence(ref, 1.0, 1.5, "cad", True) for ref in ("a", "b"))
    result = resolve_scale(6, e, relative_tolerance=.06)
    assert result.state is ScaleState.CONFLICT and result.metres_per_unit is None
    assert "SCALE_HEADER_CONFLICT" in {d.code for d in result.diagnostics}


def test_global_consistency_checks_each_witness_and_header():
    e = (ScaleEvidence("a", 1.0, 1.01, "cad", True),
         ScaleEvidence("b", 1.0, 1.10, "cad", True))
    result = resolve_scale(6, e, relative_tolerance=.06)
    assert result.state is ScaleState.CONFLICT
    assert result.metres_per_unit is None


def test_even_group_median_need_not_be_observed():
    e = (ScaleEvidence("a", 1.00, 1, "cad", True),
         ScaleEvidence("a", 1.0, 1.02, "cad", True))
    result = resolve_scale(None, e, relative_tolerance=.06)
    assert result.state is ScaleState.HINT
    assert result.metres_per_unit == pytest.approx(1.01)


def test_unverified_duplicate_permutation_invariance():
    evidence = tuple(ScaleEvidence(ref, 1.0, 1.01, "cad", verified)
                     for ref, verified in (("a", True), ("a", False), ("b", True)))
    expected = resolve_scale(None, evidence, relative_tolerance=.06)
    for order in permutations(evidence):
        assert resolve_scale(None, order, relative_tolerance=.06) == expected


def test_evidence_order_total_for_equal_factors():
    a = ScaleEvidence("same", 3.0, 1.5000000000000002, "cad", True)
    b = ScaleEvidence("same", 3.0, 1.5000000000000004, "cad", True)
    assert a.actual_length_m != b.actual_length_m
    assert a.factor == b.factor
    first = resolve_scale(None, (a, b), relative_tolerance=.01)
    second = resolve_scale(None, (b, a), relative_tolerance=.01)
    assert first == second
    assert tuple(item.actual_length_m for item in first.evidence) == (
        a.actual_length_m, b.actual_length_m)


def test_manual_witness_is_preserved():
    e = (ScaleEvidence("a", 1.0, 1, "cad", True),
         ScaleEvidence("a", 1.0, 1, "manual", True))
    assert resolve_scale(None, e, relative_tolerance=.01).state is ScaleState.CONFIRMED


def test_header_agreement_diagnostic():
    e = (ScaleEvidence("a", 1.0, 1, "cad", True),
         ScaleEvidence("b", 1.0, 1, "cad", True))
    result = resolve_scale(6, e, relative_tolerance=.01)
    assert any(item.code == "SCALE_HEADER_AGREES" for item in result.diagnostics)
