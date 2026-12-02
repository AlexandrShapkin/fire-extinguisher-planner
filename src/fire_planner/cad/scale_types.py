"""Immutable scale hints and evidence; only CONFIRMED permits metric operations."""
from dataclasses import dataclass
import math
from numbers import Real
from enum import StrEnum

from fire_planner.cad.diagnostics import Diagnostic, CadFailure


class ScaleState(StrEnum):
    UNKNOWN = "unknown"
    HINT = "hint"
    CONFLICT = "conflict"
    CONFIRMED = "confirmed"


def _failure(field: str, reason: str) -> None:
    raise CadFailure("SCALE_EVIDENCE_INVALID", f"{field}: {reason}")


@dataclass(frozen=True)
class ScaleEvidence:
    source_ref: str
    drawing_length: float
    actual_length_m: float
    origin: str
    verified: bool

    def __post_init__(self) -> None:
        if not isinstance(self.source_ref, str) or not self.source_ref:
            _failure("source_ref", "must be a non-empty string")
        if any(ord(char) < 32 or ord(char) == 127 for char in self.source_ref):
            _failure("source_ref", "must not contain control characters")
        if not isinstance(self.origin, str) or not self.origin:
            _failure("origin", "must be a non-empty string")
        for field, value in (("drawing_length", self.drawing_length), ("actual_length_m", self.actual_length_m)):
            if isinstance(value, bool) or not isinstance(value, Real):
                _failure(field, "must be a real number")
            if not math.isfinite(value) or value <= 0:
                _failure(field, "must be finite and strictly positive")
        if not isinstance(self.verified, bool):
            _failure("verified", "must be a bool")
        try:
            factor = self.actual_length_m / self.drawing_length
        except (OverflowError, ZeroDivisionError):
            _failure("factor", "must be finite and strictly positive")
        if not math.isfinite(factor) or factor <= 0:
            _failure("factor", "must be finite and strictly positive")

    @property
    def factor(self) -> float:
        return self.actual_length_m / self.drawing_length


@dataclass(frozen=True)
class ScaleResolution:
    state: ScaleState
    metres_per_unit: float | None
    evidence: tuple[ScaleEvidence, ...]
    diagnostics: tuple[Diagnostic, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.state, ScaleState):
            raise CadFailure("SCALE_RESOLUTION_INVALID", "state: must be a ScaleState")
        if not isinstance(self.evidence, tuple) or any(
            not isinstance(item, ScaleEvidence) or not item.source_ref for item in self.evidence
        ):
            raise CadFailure("SCALE_RESOLUTION_INVALID", "evidence: must be a tuple of ScaleEvidence")
        if not isinstance(self.diagnostics, tuple) or any(
            not isinstance(item, Diagnostic) for item in self.diagnostics
        ):
            raise CadFailure("SCALE_RESOLUTION_INVALID", "diagnostics: must be a tuple of Diagnostic")
        if self.state in (ScaleState.UNKNOWN, ScaleState.CONFLICT):
            if self.metres_per_unit is not None:
                raise CadFailure("SCALE_RESOLUTION_INVALID", "metres_per_unit: must be None for this state")
        else:
            if (
                isinstance(self.metres_per_unit, bool)
                or not isinstance(self.metres_per_unit, Real)
                or not math.isfinite(self.metres_per_unit)
                or self.metres_per_unit <= 0
            ):
                raise CadFailure("SCALE_RESOLUTION_INVALID", "metres_per_unit: must be finite and positive")
