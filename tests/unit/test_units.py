import pytest
from fire_planner.cad.units import metres_per_unit_hint
from fire_planner.cad.diagnostics import CadFailure

@pytest.mark.parametrize("code,value", [(1,.0254),(2,.3048),(4,.001),(5,.01),(6,1.0),(7,1000.0),(10,.9144),(14,.1)])
def test_hints(code, value): assert metres_per_unit_hint(code) == value
@pytest.mark.parametrize("value", [None, 0, 3, 8, 9, 11, 12, 13, 15, 16, 17, 18, 19, 20, 99])
def test_unknown(value): assert metres_per_unit_hint(value) is None
@pytest.mark.parametrize("value", [True, 1.0, "4", -1])
def test_invalid(value):
    with pytest.raises(CadFailure): metres_per_unit_hint(value)


@pytest.mark.parametrize("value", [False, 0.0])
def test_bool_and_float_zero_are_invalid(value):
    with pytest.raises(CadFailure):
        metres_per_unit_hint(value)
