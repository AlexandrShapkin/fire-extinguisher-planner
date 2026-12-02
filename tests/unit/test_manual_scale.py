import pytest
from fire_planner.cad.manual_scale import manual_evidence
from fire_planner.cad.diagnostics import CadFailure

def test_manual_segment():
    e=manual_evidence("page/1",(300,400),(303,404),.005)
    assert e.drawing_length == 5 and e.factor == .001 and e.origin=="manual" and e.verified is True
def test_translation_and_invalid():
    assert manual_evidence("a",(0,0),(3,4),1).factor == manual_evidence("b",(10,20),(13,24),1).factor
    for args in [(("a","b"),(0,0),1), ((0,0),(0,0),1), ((0,0),(1,1),0)]:
        with pytest.raises(CadFailure): manual_evidence("x", args[0], args[1], args[2])
