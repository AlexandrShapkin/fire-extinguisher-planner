"""Verified DXF unit hints.

This is a hint model only; a hint does not confirm a metric scale.
"""
from types import MappingProxyType

from fire_planner.cad.diagnostics import CadFailure


INSUNITS_METRES_PER_UNIT = MappingProxyType({
    1: 0.0254,
    2: 0.3048,
    4: 0.001,
    5: 0.01,
    6: 1.0,
    7: 1000.0,
    10: 0.9144,
    14: 0.1,
})


def metres_per_unit_hint(insunits: int | None) -> float | None:
    """Return a verified subset hint, never a default scale.

    The remainder of the DXF INSUNITS table is deliberately omitted until a
    verified table is recorded.
    """
    if insunits is None:
        return None
    if isinstance(insunits, bool) or not isinstance(insunits, int) or insunits < 0:
        raise CadFailure("INSUNITS_INVALID", "INSUNITS must be a non-negative integer")
    if insunits == 0:
        return None
    return INSUNITS_METRES_PER_UNIT.get(insunits)
