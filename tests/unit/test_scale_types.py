import pytest
from dataclasses import FrozenInstanceError
from fire_planner.cad.scale_types import *
from fire_planner.cad.diagnostics import Diagnostic, Severity, CadFailure

def ev(**kw): return ScaleEvidence("x", 5, 2, "manual", True)
def test_evidence_and_resolution():
    e=ev(); assert e.factor == .4
    r=ScaleResolution(ScaleState.CONFIRMED, .4, (e,), (Diagnostic("X", Severity.INFO, "x"),))
    assert r.state.value == "confirmed"
    with pytest.raises(FrozenInstanceError): e.drawing_length = 1
@pytest.mark.parametrize("a,b", [(0,2),(-1,2),(float("nan"),2),(float("inf"),2),(1,float("inf"))])
def test_bad_lengths(a,b):
    with pytest.raises(CadFailure): ScaleEvidence("x",a,b,"x",True)
def test_bad_resolution():
    e=ev()
    with pytest.raises(CadFailure): ScaleResolution(ScaleState.UNKNOWN, 1, (e,), ())
    with pytest.raises(CadFailure): ScaleResolution(ScaleState.CONFIRMED, None, (e,), ())
