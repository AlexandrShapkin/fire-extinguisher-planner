"""Explicit manual calibration evidence; only CONFIRMED permits metric operations."""
import math
from numbers import Real
from collections.abc import Sequence

from fire_planner.cad.diagnostics import CadFailure
from fire_planner.cad.scale_types import ScaleEvidence


def manual_evidence(
    source_ref: str,
    start: tuple[float, float],
    end: tuple[float, float],
    actual_length_m: float,
) -> ScaleEvidence:
    """Create caller-confirmed evidence.

    The caller is responsible for recording which view/page/units the
    coordinates belong to in ``source_ref``.
    """
    if not isinstance(source_ref, str) or not source_ref:
        raise CadFailure("SCALE_SOURCE_REF_INVALID", "source_ref must be non-empty")
    for point in (start, end):
        if (
            not isinstance(point, Sequence)
            or isinstance(point, (str, bytes))
            or len(point) != 2
            or any(isinstance(value, bool) or not isinstance(value, Real) or not math.isfinite(value) for value in point)
        ):
            raise CadFailure("SCALE_POINTS_INVALID", "points must contain two finite real coordinates")
    if isinstance(actual_length_m, bool) or not isinstance(actual_length_m, Real) or not math.isfinite(actual_length_m) or actual_length_m <= 0:
        raise CadFailure("SCALE_LENGTH_INVALID", "actual_length_m must be finite and positive")
    drawing_length = math.hypot(end[0] - start[0], end[1] - start[1])
    if not math.isfinite(drawing_length) or drawing_length == 0:
        raise CadFailure("SCALE_POINTS_COINCIDENT", "points must not be coincident")
    return ScaleEvidence(source_ref, drawing_length, actual_length_m, "manual", True)
